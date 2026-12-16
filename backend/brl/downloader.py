"""官方歷史檔下載、SHA-256 校驗、匯入與高週期抽驗。只有使用者按下按鈕才連網。"""
from __future__ import annotations

import hashlib
import io
import logging
import re
import threading
import time
import zipfile
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from . import config, storage
from .marketdb import ImportConflict, ImportRejected, Market, parse_csv_lines
from .timeutil import DAY, MIN, from_ymd, parse_tf, ymd

log = logging.getLogger("brl.download")

PREFIX = "data/futures/um/{kind}/klines/" + config.SYMBOL + "/{interval}/"
_KEY_RE = re.compile(r"<Contents><Key>([^<]+)</Key><LastModified>([^<]+)</LastModified>.*?<Size>(\d+)</Size>", re.S)


class DownloadError(Exception):
    pass


def _client() -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(60, connect=15), follow_redirects=True)


def list_remote(client: httpx.Client, kind: str, interval: str = "1m") -> dict[str, int]:
    """列出官方已發布的 zip（檔名 → 大小）。官方檔名的 1m 是分鐘、1mo 才是月。"""
    prefix = PREFIX.format(kind=kind, interval=interval)
    out: dict[str, int] = {}
    marker = ""
    for _ in range(200):
        r = client.get(config.LIST_URL, params={"delimiter": "/", "prefix": prefix, "marker": marker})
        r.raise_for_status()
        last = None
        for key, _lm, size in _KEY_RE.findall(r.text):
            last = key
            if key.endswith(".zip"):
                out[key.rsplit("/", 1)[1]] = int(size)
        if "<IsTruncated>true</IsTruncated>" not in r.text or last is None:
            break
        marker = last
    return out


def file_url(kind: str, interval: str, name: str) -> str:
    return config.BASE_URL.rstrip("/") + "/" + PREFIX.format(kind=kind, interval=interval) + name


def fetch_verified(client: httpx.Client, paths: config.Paths, kind: str, interval: str, name: str,
                   size_hint: int | None, cancel: threading.Event | None = None) -> tuple[Path, str]:
    """下載 zip 至受控暫存目錄並核對官方 .CHECKSUM。回傳（路徑, sha256）。"""
    url = file_url(kind, interval, name)
    r = client.get(url + ".CHECKSUM")
    if r.status_code == 404:
        raise DownloadError(f"官方尚未發布：{name}")
    r.raise_for_status()
    expect = r.text.split()[0].strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expect):
        raise DownloadError(f"{name}：CHECKSUM 格式無法辨認")
    budget = min(config.MAX_ZIP_BYTES, int((size_hint or config.MAX_ZIP_BYTES // 4) * 1.2) + 65536)
    storage.ensure_space(paths, budget * 12, f"下載 {name}")  # zip + 入庫與日誌成長的保守估計
    tmp = paths.tmp / (name + ".part")
    h = hashlib.sha256()
    written = 0
    try:
        with client.stream("GET", url) as resp:
            resp.raise_for_status()
            with open(tmp, "wb") as f:
                for chunk in resp.iter_bytes(1 << 16):
                    if cancel is not None and cancel.is_set():
                        raise DownloadError("已取消")
                    written += len(chunk)
                    if written > budget:
                        raise DownloadError(f"{name}：檔案超過寫入預算 {budget:,} bytes")
                    h.update(chunk)
                    f.write(chunk)
        got = h.hexdigest()
        if got != expect:
            raise DownloadError(f"{name}：SHA-256 不符（官方 {expect[:12]}…，實得 {got[:12]}…），已丟棄")
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return tmp, got


def read_zip_rows(path: Path) -> list[tuple]:
    with zipfile.ZipFile(path) as z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        if len(infos) != 1:
            raise ImportRejected(f"{path.name}：壓縮檔內容不符預期")
        if infos[0].file_size > config.MAX_CSV_BYTES:
            raise ImportRejected(f"{path.name}：解壓大小超過預算")
        with z.open(infos[0]) as f:
            return parse_csv_lines(io.TextIOWrapper(f, encoding="utf-8", newline=""))


def _month_days(ym: str) -> list[int]:
    y, m = map(int, ym.split("-"))
    d = datetime(y, m, 1, tzinfo=timezone.utc)
    out = []
    while d.month == m:
        out.append(int(d.timestamp() * 1000))
        d += timedelta(days=1)
    return out


def make_plan(market: Market, monthly: dict[str, int], daily: dict[str, int], scope: str,
              repair: bool = False, start_ms: int | None = None) -> list[dict]:
    """優先月檔，剩餘日期取日檔。已驗證完整的日不重抓（repair 時重抓不完整與衝突日）。"""
    def ym_of(name: str) -> str:
        return name[len(config.SYMBOL) + 4:-4]

    months = sorted(ym_of(n) for n in monthly)
    days = sorted(ym_of(n) for n in daily)
    if not months and not days:
        return []
    cands = ([from_ymd(days[0])] if days else []) + ([from_ymd(months[0] + "-01")] if months else [])
    earliest = min(cands)
    if scope == "year":
        now = datetime.now(timezone.utc)
        s = datetime(now.year - 1, now.month, 1, tzinfo=timezone.utc)
        lo = max(earliest, int(s.timestamp() * 1000))
    elif scope == "custom" and start_ms is not None:
        lo = max(earliest, start_ms - start_ms % DAY)
    elif scope == "update":
        b = market.bounds()
        lo = (b[0] - b[0] % DAY) if b else earliest
    else:
        lo = earliest
    info = market.day_info(0, 2**62)
    conflict_days = set()
    for (ds,) in market.conn().execute("SELECT days FROM conflicts WHERE status='pending'"):
        conflict_days.update(from_ymd(x) for x in ds.split(",") if x)

    def need(d: int) -> bool:
        if d < lo:
            return False
        st = info.get(d)
        if st is None:
            return True
        if repair:
            return st[2] != "complete" or d in conflict_days
        return False  # 已有（即使不完整）不在一般下載中重抓；用「修復」處理

    plan: list[dict] = []
    covered: set[int] = set()
    for ym in months:
        mdays = _month_days(ym)
        if any(need(d) for d in mdays):
            name = f"{config.SYMBOL}-1m-{ym}.zip"
            plan.append({"kind": "monthly", "name": name, "size": monthly[name],
                         "replace": repair and any(d in conflict_days for d in mdays)})
            covered.update(mdays)
    for ds in days:
        d = from_ymd(ds)
        if d in covered or not need(d):
            continue
        name = f"{config.SYMBOL}-1m-{ds}.zip"
        plan.append({"kind": "daily", "name": name, "size": daily[name],
                     "replace": repair and d in conflict_days})
    return plan


class Job:
    """背景下載作業。一次只處理一個檔案。"""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.thread: threading.Thread | None = None
        self.cancel = threading.Event()
        self.state: dict = {"status": "idle"}

    def running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def snapshot(self) -> dict:
        with self.lock:
            return dict(self.state)

    def _set(self, **kw) -> None:
        with self.lock:
            self.state.update(kw)

    def start(self, market: Market, paths: config.Paths, scope: str, repair: bool = False,
              start_ms: int | None = None, confirm_replace: bool = False) -> dict:
        if self.running():
            raise DownloadError("已有下載作業進行中")
        self.cancel.clear()
        self.state = {"status": "running", "scope": scope, "repair": repair, "done": 0, "total": 0,
                      "current": None, "errors": [], "conflicts": [], "reports": [], "started_at": int(time.time() * 1000)}
        self.thread = threading.Thread(
            target=self._run, args=(market, paths, scope, repair, start_ms, confirm_replace), daemon=True)
        self.thread.start()
        return self.snapshot()

    def _run(self, market: Market, paths: config.Paths, scope: str, repair: bool,
             start_ms: int | None, confirm_replace: bool) -> None:
        try:
            with _client() as client:
                self._set(current="讀取官方檔案清單…")
                try:
                    monthly = list_remote(client, "monthly")
                    daily = list_remote(client, "daily")
                except httpx.HTTPError as e:
                    raise DownloadError(f"無法取得官方檔案清單，上架邊界未知：{e}") from e
                if daily or monthly:
                    names = sorted(daily) + sorted(monthly)
                    first = min(n[len(config.SYMBOL) + 4:-4][:10] for n in names)
                    first = first if len(first) == 10 else first + "-01"
                    with market.write_lock:
                        market.conn().execute(
                            "INSERT OR REPLACE INTO meta VALUES('earliest_published',?)", (first,))
                        market.conn().execute(
                            "INSERT OR REPLACE INTO meta VALUES('latest_published',?)",
                            (max(n[len(config.SYMBOL) + 4:-4] for n in daily) if daily else "",))
                plan = make_plan(market, monthly, daily, scope, repair, start_ms)
                self._set(total=len(plan), bytes_total=sum(p["size"] for p in plan))
                for i, item in enumerate(plan):
                    if self.cancel.is_set():
                        self._set(status="cancelled", current=None)
                        return
                    self._set(current=item["name"], done=i)
                    ok = self._one(client, market, paths, item, confirm_replace)
                    if not ok:
                        self._set(status="error", current=None)
                        return
                self._set(status="done", done=len(plan), current=None, finished_at=int(time.time() * 1000))
        except storage.CapacityError as e:
            self._err(str(e))
        except DownloadError as e:
            self._err(str(e))
        except Exception as e:  # noqa: BLE001
            log.exception("download job failed")
            self._err(f"未預期錯誤：{e}")

    def _err(self, msg: str) -> None:
        with self.lock:
            self.state["errors"] = self.state.get("errors", []) + [msg]
            self.state["status"] = "error"
            self.state["current"] = None
        log.error(msg)

    def _one(self, client: httpx.Client, market: Market, paths: config.Paths, item: dict,
             confirm_replace: bool) -> bool:
        name, kind = item["name"], item["kind"]
        last_err = ""
        for attempt in range(3):
            if self.cancel.is_set():
                return False
            tmp = None
            try:
                tmp, sha = fetch_verified(client, paths, kind, "1m", name, item["size"], self.cancel)
                rows = read_zip_rows(tmp)
                rep = market.import_rows(rows, f"{kind}/{name}", sha, kind,
                                         replace=bool(item.get("replace")) and confirm_replace)
                with self.lock:
                    self.state["reports"] = (self.state["reports"] + [
                        {k: rep[k] for k in ("key", "rows", "inserted", "replaced", "duplicates")}
                        | {"gaps": len(rep["gaps"])}])[-400:]
                log.info("imported %s rows=%s inserted=%s", name, rep["rows"], rep["inserted"])
                return True
            except ImportConflict as e:
                with self.lock:
                    self.state["conflicts"] = self.state["conflicts"] + [
                        {"key": name, "days": e.days, "rows": e.rows, "message": str(e)}]
                log.warning(str(e))
                return True  # 已隔離，繼續處理其他檔；待使用者確認修復
            except ImportRejected as e:
                self._err(f"{name}：{e}（整檔未寫入）")
                return False
            except storage.CapacityError:
                raise
            except (DownloadError, httpx.HTTPError, zipfile.BadZipFile, zlib.error, EOFError, OSError) as e:
                last_err = str(e)
                if "已取消" in last_err:
                    return False
                time.sleep(1.5 * (attempt + 1))
            finally:
                if tmp is not None:
                    tmp.unlink(missing_ok=True)  # 驗證入庫後清除暫存 ZIP
        self._err(f"{name}：重試後仍失敗：{last_err}")
        return False


# ---------------------------------------------------------------- 高週期抽驗
OFFICIAL_TF = {"15m": "15m", "4H": "4h", "1D": "1d", "1W": "1w", "1M": "1mo"}


def verify_higher_tf(market: Market, paths: config.Paths, month: str) -> list[dict]:
    """抽樣對照官方 15m、4H、1D、1W、1M 月檔與本機 1m 聚合，記錄差異。"""
    results = []
    with _client() as client:
        for label, off in OFFICIAL_TF.items():
            tf = parse_tf(label)
            name = f"{config.SYMBOL}-{off}-{month}.zip"
            res = {"tf": label, "period": month, "bars": 0, "compared": 0, "mismatches": 0, "detail": ""}
            tmps: list[Path] = []
            try:
                # 官方不一定每月都有 1w / 1mo 月檔：先看清單，沒有月檔就改取該月份內的日檔
                targets = [("monthly", name)]
                if label in ("1W", "1M"):
                    if name not in list_remote(client, "monthly", off):
                        daily = list_remote(client, "daily", off)
                        targets = [("daily", n) for n in sorted(daily) if n.startswith(f"{config.SYMBOL}-{off}-{month}-")]
                        if not targets:
                            raise DownloadError(f"官方未發布 {month} 的 {off} 檔")
                rows = []
                for kind, fname in targets:
                    tmp, _sha = fetch_verified(client, paths, kind, off, fname, None)
                    tmps.append(tmp)
                    rows.extend(read_zip_rows(tmp))
                res["bars"] = len(rows)
                diffs = []
                skipped = 0
                for r in rows:
                    s, e = r[0], tf.next(r[0])
                    if tf.start(s) != s:
                        diffs.append(f"{ymd(s)} 官方開盤時間未對齊本機 {label} 邊界")
                        continue
                    mins = market.minutes(s, e)
                    if len(mins) != (e - s) // MIN:
                        skipped += 1
                        continue
                    mine = market._aggregate(tf, s, e, e).get(s)
                    res["compared"] += 1
                    if mine is None or tuple(mine[1:10]) != tuple(r[1:10]):
                        names = ["O", "H", "L", "C", "V", "Q", "N", "TBV", "TBQ"]
                        bad = [n for n, a, b in zip(names, (mine or (0,) * 10)[1:10], r[1:10]) if a != b]
                        diffs.append(f"{ymd(s)} {datetime.fromtimestamp(s/1000, tz=timezone.utc):%H:%M} 欄位不同：{','.join(bad)}")
                res["mismatches"] = len(diffs)
                res["detail"] = "; ".join(diffs[:20])
                if skipped:
                    res["detail"] = (res["detail"] + "; " if res["detail"] else "") + \
                        f"{skipped} 根因本機 1m 不完整而未比對"
            except (DownloadError, httpx.HTTPError, ImportRejected, zipfile.BadZipFile, zlib.error, EOFError, OSError) as e:
                res["detail"] = f"無法抽驗：{e}"
                res["mismatches"] = -1
            finally:
                for tmp in tmps:
                    tmp.unlink(missing_ok=True)
            with market.write_lock:
                market.conn().execute(
                    "INSERT INTO tf_checks(tf,period,checked_at,bars,compared,mismatches,detail) VALUES(?,?,?,?,?,?,?)",
                    (label, month, int(time.time() * 1000), res["bars"], res["compared"], res["mismatches"], res["detail"]))
            results.append(res)
    return results
