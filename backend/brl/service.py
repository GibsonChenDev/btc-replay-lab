"""使用者資料庫與回測服務：帳戶、策略版本、回測、操作紀錄、回放推進、回退。"""
from __future__ import annotations

import copy
import json
import random
import sqlite3
import threading
import time
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from . import SCHEMA_VERSION, engine, sessions as sess
from .engine import D, EngineError, S
from .marketdb import SCALE, Market, dec, rsi_for_bars
from .timeutil import DAY, MIN, parse_tf

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts(id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at INTEGER);
CREATE TABLE IF NOT EXISTS strategies(id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at INTEGER);
CREATE TABLE IF NOT EXISTS strategy_versions(
  id TEXT PRIMARY KEY, strategy_id TEXT NOT NULL, version INTEGER NOT NULL, description TEXT,
  checklist TEXT, conditions TEXT, tags TEXT, created_at INTEGER);
CREATE TABLE IF NOT EXISTS backtests(
  id TEXT PRIMARY KEY, name TEXT, account_id TEXT NOT NULL, strategy_version_id TEXT,
  strategy_snapshot TEXT, mode TEXT NOT NULL, initial TEXT NOT NULL, fee_bps TEXT, slip_bps TEXT,
  start_T INTEGER NOT NULL, end_T INTEGER, T INTEGER NOT NULL, max_T INTEGER NOT NULL,
  state_version INTEGER NOT NULL, config TEXT, state TEXT NOT NULL, select_info TEXT,
  seen_ack INTEGER NOT NULL DEFAULT 0, created_at INTEGER, updated_at INTEGER);
CREATE TABLE IF NOT EXISTS ops(
  backtest_id TEXT NOT NULL, seq INTEGER NOT NULL, T INTEGER NOT NULL, type TEXT NOT NULL,
  payload TEXT NOT NULL, op_id TEXT NOT NULL, created_at INTEGER,
  PRIMARY KEY(backtest_id, seq));
CREATE UNIQUE INDEX IF NOT EXISTS ops_opid ON ops(backtest_id, op_id);
CREATE TABLE IF NOT EXISTS backtest_days(
  backtest_id TEXT NOT NULL, day INTEGER NOT NULL, hash TEXT NOT NULL,
  used_from INTEGER NOT NULL, used_to INTEGER NOT NULL, used_hash TEXT NOT NULL,
  PRIMARY KEY(backtest_id, day));
CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT NOT NULL);
"""

DEFAULT_PAUSE = {"limit_fill": True, "sl": True, "tp": True, "partial_close": True, "alert": True,
                 "stop_price": True, "session": False, "market_fill": False}
MAX_ADVANCE_MIN = 10080
STATE_OPS = {"place_order", "modify_order", "cancel_order", "set_protection", "close_position",
             "add_alert", "remove_alert", "set_note", "draw_put", "draw_delete", "ack_seen"}


class ApiError(Exception):
    def __init__(self, status: int, msg: str, **extra):
        super().__init__(msg)
        self.status, self.msg, self.extra = status, msg, extra


def now_ms() -> int:
    return int(time.time() * 1000)


def new_id() -> str:
    return uuid.uuid4().hex


class Service:
    def __init__(self, user_db: Path, market: Market):
        self.path = Path(user_db)
        self.market = market
        self._local = threading.local()
        self.db_lock = threading.RLock()
        self._bt_locks: dict[str, threading.Lock] = {}
        c = self.conn()
        c.executescript(SCHEMA)
        if c.execute("SELECT v FROM settings WHERE k='schema_version'").fetchone() is None:
            c.execute("INSERT INTO settings VALUES('schema_version',?)", (json.dumps(SCHEMA_VERSION),))
        if c.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 0:
            c.execute("INSERT INTO accounts VALUES(?,?,?)", (new_id(), "預設帳戶", now_ms()))
        if c.execute("SELECT COUNT(*) FROM strategies").fetchone()[0] == 0:
            sid = new_id()
            c.execute("INSERT INTO strategies VALUES(?,?,?)", (sid, "未分類", now_ms()))
            c.execute("INSERT INTO strategy_versions VALUES(?,?,?,?,?,?,?,?)",
                      (new_id(), sid, 1, "尚未定義規則的自由練習", "[]", "", "[]", now_ms()))

    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, isolation_level=None)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=FULL")
            c.execute("PRAGMA journal_size_limit=16000000")
            self._local.c = c
        return c

    def close(self) -> None:
        c = getattr(self._local, "c", None)
        if c is not None:
            c.close()
            self._local.c = None

    # ------------------------------------------------------------ 設定
    def get_settings(self) -> dict:
        out = {r["k"]: json.loads(r["v"]) for r in self.conn().execute("SELECT k,v FROM settings")}
        out.setdefault("sessions", copy.deepcopy(sess.DEFAULT_SESSIONS))
        out.setdefault("session_display", dict(sess.DEFAULT_SESSION_DISPLAY))
        out.setdefault("levels", dict(sess.DEFAULT_LEVELS))
        return out

    def put_setting(self, k: str, v) -> None:
        if k == "schema_version":
            raise ApiError(400, "不可修改")
        if k == "sessions":
            try:
                for s in v:
                    sess.validate_session(s)
            except Exception as e:  # noqa: BLE001
                raise ApiError(400, f"時段設定無效：{e}") from e
        with self.db_lock:
            self.conn().execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (k, json.dumps(v, ensure_ascii=False)))

    # ------------------------------------------------------------ 帳戶 / 策略
    def accounts(self) -> list[dict]:
        return [dict(r) for r in self.conn().execute("SELECT * FROM accounts ORDER BY created_at")]

    def create_account(self, name: str) -> dict:
        name = (name or "").strip()
        if not name:
            raise ApiError(400, "帳戶名稱不可空白")
        a = {"id": new_id(), "name": name[:80], "created_at": now_ms()}
        with self.db_lock:
            self.conn().execute("INSERT INTO accounts VALUES(:id,:name,:created_at)", a)
        return a

    def rename_account(self, aid: str, name: str) -> None:
        with self.db_lock:
            self.conn().execute("UPDATE accounts SET name=? WHERE id=?", (name.strip()[:80], aid))

    def strategies(self) -> list[dict]:
        c = self.conn()
        used = {r[0] for r in c.execute("SELECT DISTINCT strategy_version_id FROM backtests")}
        out = []
        for s in c.execute("SELECT * FROM strategies ORDER BY created_at"):
            vs = []
            for v in c.execute("SELECT * FROM strategy_versions WHERE strategy_id=? ORDER BY version", (s["id"],)):
                d = dict(v)
                d["checklist"] = json.loads(d["checklist"] or "[]")
                d["tags"] = json.loads(d["tags"] or "[]")
                d["used"] = d["id"] in used
                vs.append(d)
            out.append({**dict(s), "versions": vs})
        return out

    def save_strategy(self, body: dict) -> dict:
        """建立策略或儲存版本。已被回測使用的版本不可改，改動另建新版本。"""
        c = self.conn()
        name = (body.get("name") or "").strip()
        with self.db_lock:
            sid = body.get("strategy_id")
            if not sid:
                if not name:
                    raise ApiError(400, "策略名稱不可空白")
                sid = new_id()
                c.execute("INSERT INTO strategies VALUES(?,?,?)", (sid, name[:80], now_ms()))
            elif name:
                c.execute("UPDATE strategies SET name=? WHERE id=?", (name[:80], sid))
            fields = (body.get("description", ""), json.dumps(body.get("checklist") or [], ensure_ascii=False),
                      body.get("conditions", ""), json.dumps(body.get("tags") or [], ensure_ascii=False))
            vid = body.get("version_id")
            used = vid and c.execute("SELECT 1 FROM backtests WHERE strategy_version_id=? LIMIT 1", (vid,)).fetchone()
            if vid and not used:
                c.execute("UPDATE strategy_versions SET description=?,checklist=?,conditions=?,tags=? WHERE id=?",
                          fields + (vid,))
                return {"strategy_id": sid, "version_id": vid, "new_version": False}
            nv = (c.execute("SELECT COALESCE(MAX(version),0) FROM strategy_versions WHERE strategy_id=?",
                            (sid,)).fetchone()[0]) + 1
            vid2 = new_id()
            c.execute("INSERT INTO strategy_versions VALUES(?,?,?,?,?,?,?,?)", (vid2, sid, nv) + fields + (now_ms(),))
            return {"strategy_id": sid, "version_id": vid2, "new_version": True, "version": nv}

    def _version_snapshot(self, vid: str) -> dict:
        r = self.conn().execute(
            "SELECT v.*, s.name AS strategy_name FROM strategy_versions v JOIN strategies s ON s.id=v.strategy_id WHERE v.id=?",
            (vid,)).fetchone()
        if r is None:
            raise ApiError(400, "找不到策略版本")
        d = dict(r)
        d["checklist"] = json.loads(d["checklist"] or "[]")
        d["tags"] = json.loads(d["tags"] or "[]")
        return d

    # ------------------------------------------------------------ 選日
    def _last_close(self, T: int) -> Decimal | None:
        r = self.market.last_close_before(T)
        return dec(r[4]) if r else None

    def _start_ok(self, T: int) -> bool:
        m = self.market.minutes(T - MIN, T + MIN)
        return len(m) == 2

    def pick_start(self, sel: dict) -> tuple[int, dict]:
        kind = sel.get("kind", "datetime")
        if kind == "datetime":
            try:
                T = sess.taipei_to_ms(sel["datetime"])
            except Exception as e:  # noqa: BLE001
                raise ApiError(400, "日期時間格式無效") from e
            if not self._start_ok(T):
                raise ApiError(400, "該起點沒有可用行情（或前一分鐘缺漏），請先下載 / 修復或另選時間")
            return T, {"kind": kind, "datetime": sel["datetime"]}
        if kind != "random":
            raise ApiError(400, "未知的選日方式")
        try:
            d0 = date.fromisoformat(sel["from"]); d1 = date.fromisoformat(sel["to"])
        except Exception as e:  # noqa: BLE001
            raise ApiError(400, "日期範圍格式無效") from e
        if d1 < d0 or (d1 - d0).days > 5000:
            raise ApiError(400, "日期範圍無效")
        weekends = bool(sel.get("include_weekends", True))
        session_id = sel.get("session_id")
        before = int(sel.get("before_min") or 0)
        cands: list[tuple[date, int]] = []
        if session_id:
            s = next((x for x in self.get_settings()["sessions"] if x["id"] == session_id), None)
            if s is None:
                raise ApiError(400, "找不到該交易時段")
            tz = ZoneInfo(s["tz"])
            ld = d0 - timedelta(days=2)
            while ld <= d1 + timedelta(days=2):
                # 先按當地歷史時區換算開盤，再以台灣顯示該開盤的日期抽樣
                if weekends or ld.weekday() < 5:
                    inst = sess.instance({**s, "weekdays_only": s.get("weekdays_only") or not weekends}, ld)
                    if inst:
                        td = sess.taipei_date(inst[0])
                        if d0 <= td <= d1:
                            cands.append((td, inst[0] - before * MIN))
                ld += timedelta(days=1)
            _ = tz
        else:
            hm = sel.get("time") or "08:00"
            d = d0
            while d <= d1:
                if weekends or d.weekday() < 5:  # 固定時間：按台灣日期篩選
                    cands.append((d, sess.taipei_to_ms(f"{d.isoformat()}T{hm}")))
                d += timedelta(days=1)
        seed = sel.get("seed") or random.randrange(1 << 31)
        rng = random.Random(seed)
        rng.shuffle(cands)
        for td, T in cands:  # 起點無可用行情時重選
            if self._start_ok(T):
                return T, {**sel, "kind": "random", "seed": seed, "picked_date": td.isoformat()}
        raise ApiError(400, "範圍內沒有任何起點具備可用行情，請先下載資料或調整範圍")

    # ------------------------------------------------------------ 回測
    def _lock(self, bid: str) -> threading.Lock:
        with self.db_lock:
            return self._bt_locks.setdefault(bid, threading.Lock())

    def _row(self, bid: str) -> sqlite3.Row:
        r = self.conn().execute("SELECT * FROM backtests WHERE id=?", (bid,)).fetchone()
        if r is None:
            raise ApiError(404, "找不到回測")
        return r

    def seen_overlaps(self, bid: str, a: int, b: int | None) -> list[dict]:
        """其他回測實際播放過、與 [a,b) 重疊的區間（排除純暖機：只計 start_T..max_T）。"""
        out = []
        for r in self.conn().execute(
                "SELECT id,name,mode,start_T,max_T FROM backtests WHERE id<>? AND max_T>start_T", (bid,)):
            if r["max_T"] > a and (b is None or r["start_T"] < b):
                out.append({"id": r["id"], "name": r["name"], "mode": r["mode"],
                            "from": r["start_T"], "to": r["max_T"]})
        return sorted(out, key=lambda x: x["from"])

    def create_backtest(self, body: dict) -> dict:
        mode = body.get("mode")
        if mode not in ("practice", "formal"):
            raise ApiError(400, "模式必須為 practice 或 formal")
        c = self.conn()
        if c.execute("SELECT 1 FROM accounts WHERE id=?", (body.get("account_id"),)).fetchone() is None:
            raise ApiError(400, "找不到帳戶")
        snap = self._version_snapshot(body.get("strategy_version_id"))
        try:
            st = engine.new_state(body.get("initial", "10000"), body.get("fee_bps", "0"), body.get("slip_bps", "0"),
                                  body.get("leverage", "1"))
        except EngineError as e:
            raise ApiError(400, str(e)) from e
        st["drawings"] = {}
        T, info = self.pick_start(body.get("select") or {})
        end_T = None
        days = body.get("days")
        if body.get("end_datetime"):
            end_T = sess.taipei_to_ms(body["end_datetime"])
        elif days:
            end_T = T + int(days) * DAY  # 連續多日
        if end_T is not None and end_T <= T:
            raise ApiError(400, "終點必須晚於起點")
        cont = self.market.contiguous_end(T)
        cov = self.market.coverage()
        bid = new_id()
        cfg = {"pause": dict(DEFAULT_PAUSE)}
        name = body.get("name") or f"{'正式' if mode == 'formal' else '練習'} {sess.utc_iso(T + 8 * 3600_000)}"
        with self.db_lock:
            c.execute(
                "INSERT INTO backtests(id,name,account_id,strategy_version_id,strategy_snapshot,mode,initial,fee_bps,"
                "slip_bps,start_T,end_T,T,max_T,state_version,config,state,select_info,seen_ack,created_at,updated_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (bid, name[:120], body["account_id"], snap["id"], json.dumps(snap, ensure_ascii=False), mode,
                 st["initial"], st["fee_bps"], st["slip_bps"], T, end_T, T, T, 1, json.dumps(cfg),
                 json.dumps(st), json.dumps(info, ensure_ascii=False), 0, now_ms(), now_ms()))
        out = self.snapshot(bid)
        out["validation"] = {
            "contiguous_until": cont,
            "end_covered": end_T is None or cont >= end_T,
            "history_first": cov["first"],
            "gaps_before_start": [g for g in cov["gaps"] if g["to"] <= T][-5:],
        }
        return out

    def list_backtests(self) -> list[dict]:
        out = []
        for r in self.conn().execute(
                "SELECT b.id,b.name,b.mode,b.account_id,b.strategy_version_id,b.strategy_snapshot,b.start_T,b.end_T,"
                "b.T,b.max_T,b.initial,b.fee_bps,b.slip_bps,b.created_at,b.updated_at,b.state,a.name AS account_name "
                "FROM backtests b LEFT JOIN accounts a ON a.id=b.account_id ORDER BY b.updated_at DESC"):
            d = dict(r)
            st = json.loads(d.pop("state"))
            snap = json.loads(d.pop("strategy_snapshot") or "{}")
            d["strategy"] = f"{snap.get('strategy_name', '')} v{snap.get('version', '')}"
            d["balance"] = st["balance"]
            d["closed_trades"] = sum(1 for t in st["trades"] if t["closed_T"] is not None)
            d["open_position"] = st["position"] is not None
            out.append(d)
        return out

    def delete_backtest(self, bid: str) -> None:
        r = self._row(bid)
        if r["mode"] == "formal":
            raise ApiError(403, "正式回測紀錄不可刪除")
        with self.db_lock:
            c = self.conn()
            c.execute("BEGIN")
            c.execute("DELETE FROM ops WHERE backtest_id=?", (bid,))
            c.execute("DELETE FROM backtest_days WHERE backtest_id=?", (bid,))
            c.execute("DELETE FROM backtests WHERE id=?", (bid,))
            c.execute("COMMIT")

    def data_check(self, bid: str) -> list[dict]:
        """已使用的行情內容是否仍相符（來源變更 → 禁止直接續播）。

        每個播放過的 UTC 日記錄當時的整日雜湊與「實際用到的區間」雜湊。整日雜湊相同即通過；
        不同時（例如同一日稍後的缺口被修復）只比對實際用過的區間，未用到的分鐘變動不算不符。
        """
        used = self.conn().execute(
            "SELECT day,hash,used_from,used_to,used_hash FROM backtest_days WHERE backtest_id=? ORDER BY day",
            (bid,)).fetchall()
        if not used:
            return []
        cur = self.market.day_info(used[0]["day"], used[-1]["day"])
        bad = []
        for u in used:
            now = cur.get(u["day"])
            if now is None:
                bad.append({"day": u["day"], "problem": "missing"})
            elif now[1] != u["hash"] and self.market.range_hash(u["used_from"], u["used_to"]) != u["used_hash"]:
                bad.append({"day": u["day"], "problem": "changed"})
        return bad

    def snapshot(self, bid: str, row: sqlite3.Row | None = None, light: bool = False) -> dict:
        r = row or self._row(bid)
        st = json.loads(r["state"])
        T = r["T"]
        lc = self._last_close(T)
        unreal = engine.unrealized(st, lc) if lc is not None else Decimal(0)
        out = {
            "id": r["id"], "name": r["name"], "mode": r["mode"], "account_id": r["account_id"],
            "strategy": json.loads(r["strategy_snapshot"] or "{}"),
            "T": T, "start_T": r["start_T"], "end_T": r["end_T"], "max_T": r["max_T"],
            "state_version": r["state_version"], "config": json.loads(r["config"] or "{}"),
            "initial": st["initial"], "balance": st["balance"], "fee_bps": st["fee_bps"], "slip_bps": st["slip_bps"],
            "leverage": st.get("leverage", 1), "liquidation": bool(st.get("liquidation")),
            "liq_price": (lambda x: S(x.quantize(Decimal("0.1"))) if x is not None else None)(engine.liq_price(st)),
            "last_close": S(lc) if lc is not None else None,
            "unrealized": S(unreal), "equity": S(D(st["balance"]) + unreal),
            "position": st["position"], "entry_order": st["entry_order"], "reduce_orders": st["reduce_orders"],
            "alerts": st["alerts"], "trades": st["trades"], "events": st["events"][-300:],
            "drawings": st.get("drawings", {}),
            "seen_ack": bool(r["seen_ack"]), "select_info": json.loads(r["select_info"] or "{}"),
            "at_end": r["end_T"] is not None and T >= r["end_T"],
        }
        if not light:
            out["data_issues"] = self.data_check(bid)
            out["seen_overlaps"] = self.seen_overlaps(bid, r["start_T"], r["end_T"]) if r["mode"] == "formal" else []
        return out

    def _commit(self, c: sqlite3.Connection, r: sqlite3.Row, st: dict, T: int, extra_sql: list | None = None) -> int:
        ver = r["state_version"] + 1
        c.execute("BEGIN IMMEDIATE")
        try:
            cur = c.execute(
                "UPDATE backtests SET state=?,T=?,max_T=MAX(max_T,?),state_version=?,updated_at=? "
                "WHERE id=? AND state_version=?",
                (json.dumps(st, ensure_ascii=False), T, T, ver, now_ms(), r["id"], r["state_version"]))
            if cur.rowcount != 1:
                raise ApiError(409, "狀態已變更，請以最新狀態重試")
            for sql, args in extra_sql or []:
                c.execute(sql, args)
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
        return ver

    def _guard(self, bid: str, state_version, op_id: str | None):
        """回測 ID、狀態版本及操作 ID 檢查。回傳 (row, duplicate)。"""
        r = self._row(bid)
        if op_id:
            if self.conn().execute("SELECT 1 FROM ops WHERE backtest_id=? AND op_id=?", (bid, op_id)).fetchone():
                return r, True  # 重送：不得重複成交
        if state_version is None or int(state_version) != r["state_version"]:
            raise ApiError(409, "收到過期的請求（狀態版本不符），已忽略", current=self.snapshot(bid, r, light=True))
        return r, False

    # ------------------------------------------------------------ 人工操作
    def apply_op(self, bid: str, body: dict) -> dict:
        typ = body.get("type")
        op_id = body.get("op_id")
        if typ not in STATE_OPS or not op_id:
            raise ApiError(400, "無效的操作")
        lock = self._lock(bid)
        if not lock.acquire(blocking=False):
            raise ApiError(409, "同一回測一次只允許一個操作，請稍候")
        try:
            r, dup = self._guard(bid, body.get("state_version"), op_id)
            if dup:
                return {**self.snapshot(bid, r), "duplicate": True}
            st = json.loads(r["state"])
            T = r["T"]
            payload = body.get("payload") or {}
            if typ not in ("draw_put", "draw_delete", "set_note", "ack_seen") and self.data_check(bid):
                raise ApiError(409, "此回測已使用的行情內容與目前資料不符，禁止續播；請還原相符資料或另建回測")
            try:
                self._apply(st, T, typ, payload)
            except EngineError as e:
                raise ApiError(400, str(e)) from e
            c = self.conn()
            seq = c.execute("SELECT COALESCE(MAX(seq),0)+1 FROM ops WHERE backtest_id=?", (bid,)).fetchone()[0]
            extra = [("INSERT INTO ops VALUES(?,?,?,?,?,?,?)",
                      (bid, seq, T, typ, json.dumps(payload, ensure_ascii=False, sort_keys=True), op_id, now_ms()))]
            if typ == "ack_seen":
                extra.append(("UPDATE backtests SET seen_ack=1 WHERE id=?", (bid,)))
            with self.db_lock:
                self._commit(c, r, st, T, extra)
            return {**self.snapshot(bid), "effective_from": T}
        finally:
            lock.release()

    def _apply(self, st: dict, T: int, typ: str, p: dict) -> None:
        lc = self._last_close(T)
        if lc is None:
            raise EngineError("沒有可見的收盤價")
        if typ == "place_order":
            engine.place_order(st, T, lc, side=p.get("side"), type=p.get("order_type"), qty=p.get("qty"),
                               limit=p.get("limit"), sl=p.get("sl"), tp=p.get("tp"))
        elif typ == "modify_order":
            engine.modify_order(st, T, lc, qty=p.get("qty"), limit=p.get("limit"),
                                sl=p.get("sl", ""), tp=p.get("tp", ""))
        elif typ == "cancel_order":
            engine.cancel_order(st, T, int(p.get("order_id", -1)))
        elif typ == "set_protection":
            engine.set_protection(st, T, lc, sl=p.get("sl", ""), tp=p.get("tp", ""))
        elif typ == "close_position":
            engine.close_position(st, T, p.get("qty"))
        elif typ == "add_alert":
            engine.add_alert(st, T, lc, p.get("price"), p.get("kind", "alert"), p.get("note", ""))
        elif typ == "remove_alert":
            engine.remove_alert(st, int(p.get("alert_id", -1)))
        elif typ == "set_note":
            engine.set_note(st, int(p.get("trade_id", -1)), str(p.get("note", "")))
        elif typ == "draw_put":
            d = p.get("drawing") or {}
            if not d.get("id") or not d.get("type"):
                raise EngineError("繪圖物件無效")
            if len(st.setdefault("drawings", {})) >= 2000 and d["id"] not in st["drawings"]:
                raise EngineError("繪圖物件數量已達上限")
            st["drawings"][str(d["id"])] = d
        elif typ == "draw_delete":
            st.setdefault("drawings", {}).pop(str(p.get("id")), None)
        elif typ == "ack_seen":
            pass

    def set_config(self, bid: str, cfg: dict) -> dict:
        r = self._row(bid)
        cur = json.loads(r["config"] or "{}")
        if "pause" in cfg:
            cur["pause"] = {k: bool(cfg["pause"].get(k, v)) for k, v in DEFAULT_PAUSE.items()}
        with self.db_lock:
            self.conn().execute("UPDATE backtests SET config=? WHERE id=?", (json.dumps(cur), bid))
        return cur

    def extend(self, bid: str, end_T: int | None) -> dict:
        """延長（或取消）回測終點。只能往後。"""
        r = self._row(bid)
        if end_T is not None and end_T < r["T"]:
            raise ApiError(400, "終點不可早於目前模擬時間")
        if end_T is not None and end_T % MIN:
            raise ApiError(400, "終點必須為整分鐘")
        with self.db_lock:
            self.conn().execute("UPDATE backtests SET end_T=? WHERE id=?", (end_T, bid))
        return self.snapshot(bid)

    # ------------------------------------------------------------ 回放推進
    def advance(self, bid: str, body: dict) -> dict:
        lock = self._lock(bid)
        if not lock.acquire(blocking=False):
            raise ApiError(409, "同一回測一次只允許一個推進操作")
        try:
            r, _dup = self._guard(bid, body.get("state_version"), None)
            T0 = r["T"]
            if body.get("to") is not None:
                target = int(body["to"])
            elif body.get("next_bar_tf"):
                tf = parse_tf(body["next_bar_tf"])
                target = tf.next(tf.start(T0))  # 作用中圖的下一個收盤邊界
            else:
                n = int(body.get("minutes") or 1)
                if n <= 0:
                    raise ApiError(400, "推進分鐘數必須為正整數")
                target = T0 + n * MIN
            if target % MIN or target <= T0:
                raise ApiError(400, "目標時間無效（不能倒退模擬時間）")
            target = min(target, T0 + MAX_ADVANCE_MIN * MIN)
            reason = "target"
            info: dict = {}
            if r["end_T"] is not None:
                if T0 >= r["end_T"]:
                    return {**self.snapshot(bid, r), "stop": {"reason": "end"}, "advanced": 0, "new_events": []}
                if target >= r["end_T"]:
                    target, reason = r["end_T"], "end"
            issues = self.data_check(bid)
            if issues:
                raise ApiError(409, "此回測已使用的行情內容與目前資料不符，禁止直接續播；請還原相符資料或另建回測",
                               data_issues=issues)
            if r["mode"] == "formal" and not r["seen_ack"]:
                ov = [o for o in self.seen_overlaps(bid, T0, None) if o["to"] > T0]
                if ov:
                    first = min(o["from"] for o in ov)
                    if first <= T0:
                        return {**self.snapshot(bid, r), "stop": {"reason": "seen", "overlaps": ov},
                                "advanced": 0, "new_events": []}
                    if target > first:
                        target, reason = first, "seen"
                        info["overlaps"] = ov
            st = json.loads(r["state"])
            cfg = json.loads(r["config"] or "{}").get("pause", DEFAULT_PAUSE)
            bounds = sess.session_boundaries(self.get_settings()["sessions"], T0, target) if cfg.get("session") else {}
            rows = self.market.minutes(T0, target)
            T = T0
            new_events: list[dict] = []
            i = 0
            while T < target:
                if i >= len(rows) or rows[i][0] != T:
                    # 缺漏：停在缺口前，不跳過、不補值
                    nxt = rows[i][0] if i < len(rows) else None
                    reason, info = "gap", {"gap_from": T, "gap_to": nxt}
                    break
                row = rows[i]
                i += 1
                evs = engine.step(st, T, dec(row[1]), dec(row[2]), dec(row[3]), dec(row[4]))
                T += MIN
                if T in bounds:
                    for nm in bounds[T]:
                        ev = {"T": T, "type": "session", "name": nm}
                        st["events"].append(ev)
                        evs.append(ev)
                new_events.extend(evs)
                hit = [e for e in evs if e["type"] == "order_rejected" or cfg.get(e["type"])
                       or e["type"] == "liquidation"]
                if hit:  # 同分鐘事件處理完成後停在該分鐘結束
                    if T < target or reason == "target":
                        reason, info = "event", {"events": hit}
                    break
            if T == T0:
                return {**self.snapshot(bid, r), "stop": {"reason": reason, **info}, "advanced": 0, "new_events": []}
            d0, d1 = T0 - T0 % DAY, (T - MIN) - (T - MIN) % DAY
            extra = []
            for d, v in self.market.day_info(d0, d1).items():
                # 記錄本回測在該日實際用到的區間與其內容雜湊（重看同一段不會縮小區間）
                old = self.conn().execute(
                    "SELECT used_from,used_to FROM backtest_days WHERE backtest_id=? AND day=?", (bid, d)).fetchone()
                uf = max(d, r["start_T"])
                ut = max(min(d + DAY, T), old["used_to"] if old else 0)
                extra.append(("INSERT OR REPLACE INTO backtest_days VALUES(?,?,?,?,?,?)",
                              (bid, d, v[1], uf, ut, self.market.range_hash(uf, ut))))
            with self.db_lock:
                self._commit(self.conn(), r, st, T, extra)
            return {**self.snapshot(bid), "stop": {"reason": reason, **info},
                    "advanced": (T - T0) // MIN, "new_events": new_events}
        finally:
            lock.release()

    # ------------------------------------------------------------ 練習回退
    def rebuild(self, r: sqlite3.Row, ops: list[sqlite3.Row], target: int) -> dict:
        """以起始狀態及帶模擬時間的操作紀錄重建 target 時點的狀態。"""
        st = engine.new_state(r["initial"], r["fee_bps"], r["slip_bps"],
                              json.loads(r["state"]).get("leverage", 1),
                              json.loads(r["state"]).get("liquidation", False))
        st["drawings"] = {}
        T = r["start_T"]

        def run_to(t_end: int) -> None:
            nonlocal T
            while T < t_end:
                chunk_end = min(t_end, T + 1440 * MIN)
                rows = self.market.minutes(T, chunk_end)
                if len(rows) != (chunk_end - T) // MIN:
                    raise ApiError(409, "重建所需的行情缺漏，無法回退到該時點")
                for row in rows:
                    engine.step(st, row[0], dec(row[1]), dec(row[2]), dec(row[3]), dec(row[4]))
                T = chunk_end

        for op in ops:
            if op["T"] >= target:
                break
            run_to(op["T"])
            try:
                self._apply(st, op["T"], op["type"], json.loads(op["payload"]))
            except EngineError:
                pass  # 原本就成功的操作不應失敗；保守略過
        run_to(target)
        return st

    def rewind(self, bid: str, body: dict) -> dict:
        lock = self._lock(bid)
        if not lock.acquire(blocking=False):
            raise ApiError(409, "同一回測一次只允許一個操作")
        try:
            r, _ = self._guard(bid, body.get("state_version"), None)
            if r["mode"] != "practice":
                raise ApiError(403, "正式模式不可回退或改寫成交")
            target = int(body.get("to", r["start_T"]))
            if target % MIN or target < r["start_T"] or target > r["T"]:
                raise ApiError(400, "回退目標必須在本次起點與目前時間之間")
            c = self.conn()
            ops = c.execute("SELECT * FROM ops WHERE backtest_id=? ORDER BY seq", (bid,)).fetchall()
            drop = [o for o in ops if o["T"] >= target]
            if not body.get("confirm"):
                return {"preview": True, "target": target, "discard_ops": len(drop),
                        "discard_types": sorted({o["type"] for o in drop})}
            st = self.rebuild(r, ops, target)
            ver = r["state_version"] + 1
            with self.db_lock:
                c.execute("BEGIN IMMEDIATE")
                try:
                    cur = c.execute(
                        "UPDATE backtests SET state=?,T=?,state_version=?,updated_at=? WHERE id=? AND state_version=?",
                        (json.dumps(st, ensure_ascii=False), target, ver, now_ms(), bid, r["state_version"]))
                    if cur.rowcount != 1:
                        raise ApiError(409, "狀態已變更，請重試")
                    c.execute("DELETE FROM ops WHERE backtest_id=? AND T>=?", (bid, target))
                    c.execute("COMMIT")
                except BaseException:
                    c.execute("ROLLBACK")
                    raise
            return {**self.snapshot(bid), "rewound": True, "discarded_ops": len(drop)}
        finally:
            lock.release()

    # ------------------------------------------------------------ 圖表資料
    def klines(self, bid: str, tf_label: str, before: int | None, limit: int, rsi_period: int | None,
               rsi_live: bool) -> dict:
        r = self._row(bid)
        T = r["T"]
        tf = parse_tf(tf_label)
        bars, more = self.market.bars(tf, T, before, limit)
        rs = rsi_for_bars(self.market, tf, rsi_period, bars, T, rsi_live) if rsi_period else [None] * len(bars)
        f = float(SCALE)
        out = []
        for b, x in zip(bars, rs):
            e = min(tf.next(b[0]), T)
            out.append([b[0], b[1] / f, b[2] / f, b[3] / f, b[4] / f, b[5] / f, x,
                        1 if b[10] != (e - b[0]) // MIN else 0])
        return {"T": T, "state_version": r["state_version"], "tf": tf.label, "bars": out, "has_more": more,
                "forming": bool(bars) and tf.next(bars[-1][0]) > T and (before is None or bars[-1][0] < before)}

    def session_data(self, bid: str, a: int, b: int) -> dict:
        r = self._row(bid)
        T = r["T"]
        cfg = self.get_settings()
        a = max(a, T - 40 * DAY)
        items = []
        for s in cfg["sessions"]:
            if s.get("enabled"):
                items.extend(sess.session_view(self.market, s, cfg["session_display"], a, b, T))
        return {"T": T, "sessions": items, "levels": sess.levels(self.market, max(a, T - 400 * DAY), b, T)}
