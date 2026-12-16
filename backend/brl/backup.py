"""匯出、匯入與每日自動備份（規格 §6）。不重複打包行情，只附來源與雜湊清單。"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import uuid
import zipfile
from datetime import datetime
from pathlib import Path

from . import SCHEMA_VERSION, __version__, config, storage

REQUIRED = {"accounts", "strategies", "strategy_versions", "backtests", "ops", "backtest_days", "settings"}


class BackupError(Exception):
    pass


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def make_archive(paths: config.Paths, market, dest: Path) -> Path:
    """一致性快照 user.db → zip（含 manifest）。"""
    est = (paths.user_db.stat().st_size if paths.user_db.exists() else 0) * 2 + 1_000_000
    storage.ensure_space(paths, est, "備份 / 匯出")
    tmp_db = paths.tmp / f"snap-{uuid.uuid4().hex}.db"
    tmp_zip = dest.with_suffix(".part")
    try:
        src = sqlite3.connect(paths.user_db)
        dst = sqlite3.connect(tmp_db)
        with dst:
            src.backup(dst)
        src.close()
        dst.execute("PRAGMA journal_mode=DELETE")
        dst.close()
        mc = market.conn()
        manifest = {
            "app": "BTC Replay Lab", "app_version": __version__, "schema_version": SCHEMA_VERSION,
            "created_at": int(time.time() * 1000), "user_db_sha256": _sha(tmp_db),
            "note": "不含行情資料；sources 為官方來源檔與雜湊清單，可用以重新下載並核對。",
            "sources": [{"key": k, "sha256": s} for k, s in mc.execute("SELECT key,sha256 FROM sources ORDER BY key")],
        }
        with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(tmp_db, "user.db")
            z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
        with zipfile.ZipFile(tmp_zip) as z:  # 寫完即驗證
            if z.testzip() is not None:
                raise BackupError("備份檔驗證失敗")
        tmp_zip.replace(dest)
        return dest
    finally:
        tmp_db.unlink(missing_ok=True)
        tmp_zip.unlink(missing_ok=True)


def auto_backup(paths: config.Paths, market) -> Path | None:
    """每日首次啟動時自動備份；成功後才輪替，保留最近三份。"""
    today = datetime.now().strftime("%Y%m%d")
    if any(paths.backups.glob(f"auto-{today}-*.zip")):
        return None
    dest = paths.backups / f"auto-{today}-{datetime.now():%H%M%S}.zip"
    make_archive(paths, market, dest)
    autos = sorted(paths.backups.glob("auto-*.zip"))
    for old in autos[:-config.AUTO_BACKUP_KEEP]:
        old.unlink(missing_ok=True)
    return dest


def list_backups(paths: config.Paths) -> list[dict]:
    return [{"name": p.name, "size": p.stat().st_size, "mtime": int(p.stat().st_mtime * 1000)}
            for p in sorted(paths.backups.glob("*.zip"), reverse=True)]


def _ops(c: sqlite3.Connection, schema: str, bid: str) -> list[tuple]:
    return [tuple(r) for r in c.execute(
        f"SELECT seq,T,type,payload,op_id FROM {schema}.ops WHERE backtest_id=? ORDER BY seq", (bid,))]


def inspect(paths: config.Paths, market, zpath: Path) -> dict:
    """在暫存區驗證匯入內容並比對衝突。不修改任何本機資料。"""
    token = uuid.uuid4().hex
    work = paths.tmp / f"import-{token}.db"
    rep: dict = {"token": token, "ok": False, "errors": [], "conflicts": [], "new_backtests": 0,
                 "updated_backtests": 0, "same_backtests": 0, "skipped_practice": 0, "market_issues": []}
    try:
        try:
            with zipfile.ZipFile(zpath) as z:
                if z.testzip() is not None:
                    raise BackupError("壓縮檔損壞")
                names = set(z.namelist())
                if not {"user.db", "manifest.json"} <= names:
                    raise BackupError("不是 BTC Replay Lab 的備份檔")
                manifest = json.loads(z.read("manifest.json"))
                info = z.getinfo("user.db")
                storage.ensure_space(paths, info.file_size * 3, "匯入")
                with z.open("user.db") as src, open(work, "wb") as dst:
                    while chunk := src.read(1 << 20):
                        dst.write(chunk)
        except (BackupError, storage.CapacityError):
            raise
        except Exception as e:  # noqa: BLE001 — 損壞的壓縮檔可能丟出 zlib.error、EOFError 等各種例外
            raise BackupError(f"備份檔無法讀取或已損壞：{e}") from e
        if manifest.get("schema_version", 0) > SCHEMA_VERSION:
            raise BackupError("備份來自較新版本的程式，無法匯入")
        if manifest.get("schema_version") != SCHEMA_VERSION:
            raise BackupError("備份版本不相容")
        if _sha(work) != manifest.get("user_db_sha256"):
            raise BackupError("備份內容雜湊不符，檔案可能已損壞")
        try:
            ic = sqlite3.connect(work)
            if ic.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise BackupError("備份資料庫完整性檢查失敗")
            tables = {r[0] for r in ic.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            ic.close()
        except sqlite3.DatabaseError as e:
            raise BackupError(f"備份資料庫損壞：{e}") from e
        if not REQUIRED <= tables:
            raise BackupError("備份缺少必要資料表")
        c = sqlite3.connect(paths.user_db)
        c.row_factory = sqlite3.Row
        c.execute("ATTACH DATABASE ? AS imp", (str(work),))
        try:
            for r in c.execute(
                    "SELECT i.id FROM imp.strategy_versions i JOIN main.strategy_versions m ON m.id=i.id "
                    "WHERE i.description IS NOT m.description OR i.checklist IS NOT m.checklist "
                    "OR i.conditions IS NOT m.conditions OR i.tags IS NOT m.tags OR i.version<>m.version"):
                rep["conflicts"].append(f"策略版本 {r['id'][:8]} 內容與本機不同")
            plan = {}
            for ib in c.execute("SELECT * FROM imp.backtests"):
                lb = c.execute("SELECT * FROM main.backtests WHERE id=?", (ib["id"],)).fetchone()
                if lb is None:
                    plan[ib["id"]] = "new"
                    rep["new_backtests"] += 1
                    continue
                io, lo = _ops(c, "imp", ib["id"]), _ops(c, "main", ib["id"])
                if io == lo and ib["T"] == lb["T"] and ib["state"] == lb["state"]:
                    plan[ib["id"]] = "same"
                    rep["same_backtests"] += 1
                elif ib["mode"] == "formal" or lb["mode"] == "formal":
                    if lo == io[:len(lo)] and ib["T"] >= lb["T"] and (len(io) > len(lo) or ib["T"] > lb["T"]):
                        plan[ib["id"]] = "update"
                        rep["updated_backtests"] += 1
                    elif io == lo[:len(io)] and ib["T"] <= lb["T"]:
                        rep["conflicts"].append(f"正式回測「{lb['name']}」：備份進度較舊，不可覆蓋本機較新進度")
                    else:
                        rep["conflicts"].append(f"正式回測「{lb['name']}」：備份與本機操作紀錄分歧")
                elif (ib["updated_at"] or 0) > (lb["updated_at"] or 0):
                    plan[ib["id"]] = "update"
                    rep["updated_backtests"] += 1
                else:
                    plan[ib["id"]] = "keep"
                    rep["skipped_practice"] += 1
            days = {}
            for r in c.execute("SELECT backtest_id,day,hash FROM imp.backtest_days"):
                days.setdefault(r["day"], set()).add(r["hash"])
            if days:
                local = market.day_info(min(days), max(days))
                miss = sum(1 for d in days if d not in local)
                diff = sum(1 for d, hs in days.items() if d in local and hs != {local[d][1]})
                if miss:
                    rep["market_issues"].append(f"{miss} 個交易日的行情本機尚未下載：相關回測僅可檢視，待下載核對相符後才能續播")
                if diff:
                    rep["market_issues"].append(f"{diff} 個交易日的行情內容與備份當時不同：若回測用到的區間確實不同，將禁止續播")
            rep["plan"] = plan
        finally:
            c.execute("DETACH DATABASE imp")
            c.close()
        rep["ok"] = not rep["conflicts"]
        if rep["conflicts"]:
            rep["errors"].append("偵測到衝突，首版整批拒絕、不自動合併；本機資料未變更")
    except (BackupError, storage.CapacityError) as e:
        rep["errors"].append(str(e))
    if not rep["ok"]:
        work.unlink(missing_ok=True)
    return rep


def apply(paths: config.Paths, market, svc, token: str, plan: dict) -> dict:
    """覆蓋前先備份；單一交易寫入，失敗完整回滾。不移除本機已有的正式紀錄或已看區間。"""
    work = paths.tmp / f"import-{token}.db"
    if not work.exists():
        raise BackupError("匯入暫存已失效，請重新選擇檔案")
    pre = paths.backups / f"pre-import-{datetime.now():%Y%m%d-%H%M%S}.zip"
    make_archive(paths, market, pre)
    for old in sorted(paths.backups.glob("pre-import-*.zip"))[:-config.AUTO_BACKUP_KEEP]:
        old.unlink(missing_ok=True)
    with svc.db_lock:
        c = sqlite3.connect(paths.user_db, isolation_level=None)
        try:
            c.execute("ATTACH DATABASE ? AS imp", (str(work),))
            c.execute("BEGIN IMMEDIATE")
            try:
                c.execute("INSERT OR IGNORE INTO main.accounts SELECT * FROM imp.accounts")
                c.execute("INSERT OR IGNORE INTO main.strategies SELECT * FROM imp.strategies")
                c.execute("INSERT OR IGNORE INTO main.strategy_versions SELECT * FROM imp.strategy_versions")
                c.execute("INSERT OR REPLACE INTO main.settings SELECT * FROM imp.settings WHERE k<>'schema_version'")
                for bid, act in plan.items():
                    if act not in ("new", "update"):
                        continue
                    if act == "update":
                        # 保留本機已看區間：max_T 取較大者
                        old = c.execute("SELECT max_T FROM main.backtests WHERE id=?", (bid,)).fetchone()
                        c.execute("DELETE FROM main.backtests WHERE id=?", (bid,))
                        c.execute("DELETE FROM main.ops WHERE backtest_id=?", (bid,))
                    c.execute("INSERT INTO main.backtests SELECT * FROM imp.backtests WHERE id=?", (bid,))
                    if act == "update" and old:
                        c.execute("UPDATE main.backtests SET max_T=MAX(max_T,?) WHERE id=?", (old[0], bid))
                    c.execute("INSERT INTO main.ops SELECT * FROM imp.ops WHERE backtest_id=?", (bid,))
                    c.execute("INSERT OR IGNORE INTO main.backtest_days SELECT * FROM imp.backtest_days WHERE backtest_id=?", (bid,))
                c.execute("COMMIT")
            except BaseException:
                c.execute("ROLLBACK")
                raise
            c.execute("DETACH DATABASE imp")
        finally:
            c.close()
    work.unlink(missing_ok=True)
    return {"applied": True, "pre_import_backup": pre.name}
