"""行情資料庫：1m 為唯一基準，高週期只做快取。

價格與數量以定點整數（×1e6）保存，匯入時驗證可精確表示，否則拒絕。
"""
from __future__ import annotations

import hashlib
import sqlite3
import threading
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterable, Iterator

from . import config
from .timeutil import DAY, HOUR, MIN, TF, ymd

SCALE = 1_000_000
_DSCALE = Decimal(SCALE)

SCHEMA = """
CREATE TABLE IF NOT EXISTS klines(
  open_time INTEGER PRIMARY KEY,
  o INTEGER NOT NULL, h INTEGER NOT NULL, l INTEGER NOT NULL, c INTEGER NOT NULL,
  v INTEGER NOT NULL, q INTEGER NOT NULL, n INTEGER NOT NULL,
  tbv INTEGER NOT NULL, tbq INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS agg_1h(
  open_time INTEGER PRIMARY KEY,
  o INTEGER, h INTEGER, l INTEGER, c INTEGER, v INTEGER, q INTEGER, n INTEGER,
  tbv INTEGER, tbq INTEGER, cnt INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS days(
  day INTEGER PRIMARY KEY, rows INTEGER NOT NULL, hash TEXT NOT NULL,
  status TEXT NOT NULL, source TEXT, verified_at INTEGER);
CREATE TABLE IF NOT EXISTS sources(
  key TEXT PRIMARY KEY, sha256 TEXT NOT NULL, kind TEXT NOT NULL,
  first_ms INTEGER, last_ms INTEGER, rows INTEGER, imported_at INTEGER);
CREATE TABLE IF NOT EXISTS conflicts(
  id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL, sha256 TEXT,
  days TEXT NOT NULL, rows INTEGER NOT NULL, sample TEXT, detected_at INTEGER,
  status TEXT NOT NULL DEFAULT 'pending');
CREATE TABLE IF NOT EXISTS tf_checks(
  id INTEGER PRIMARY KEY AUTOINCREMENT, tf TEXT, period TEXT, checked_at INTEGER,
  bars INTEGER, compared INTEGER, mismatches INTEGER, detail TEXT);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


class ImportRejected(Exception):
    """檔案內容無效，整檔回滾。"""


class ImportConflict(Exception):
    """官方資料與現存列不同，已隔離等待使用者確認修復。"""

    def __init__(self, msg: str, days: list[str], rows: int):
        super().__init__(msg)
        self.days = days
        self.rows = rows


def to_fixed(s: str) -> int:
    try:
        d = Decimal(s)
    except (InvalidOperation, ValueError) as e:
        raise ImportRejected(f"無效數值：{s!r}") from e
    if not d.is_finite():
        raise ImportRejected(f"無效數值：{s!r}")
    x = d * _DSCALE
    i = int(x)
    if x != i:
        raise ImportRejected(f"數值精度超出定點範圍：{s!r}")
    return i


def dec(i: int) -> Decimal:
    return Decimal(i) / _DSCALE


def _norm_time(t: int) -> int:
    """辨認時間單位並統一為 UTC 毫秒。"""
    if t >= 10**17:  # 奈秒
        if t % 1_000_000:
            raise ImportRejected(f"時間無法換算為毫秒：{t}")
        return t // 1_000_000
    if t >= 10**14:  # 微秒
        if t % 1000:
            raise ImportRejected(f"時間無法換算為毫秒：{t}")
        return t // 1000
    if t < 10**11:  # 秒
        return t * 1000
    return t


def parse_csv_lines(lines: Iterable[str]) -> list[tuple]:
    """串流解析官方 Kline CSV，驗證每列並回傳定點列。"""
    rows: list[tuple] = []
    seen: dict[int, tuple] = {}
    first = True
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        parts = line.split(",")
        if first:
            first = False
            if not parts[0].strip().lstrip("-").isdigit():
                if parts[0].strip().lower() != "open_time":
                    raise ImportRejected(f"無法辨認的表頭：{line[:60]!r}")
                continue
        if len(parts) < 11:
            raise ImportRejected(f"欄位不足：{line[:80]!r}")
        try:
            t = _norm_time(int(parts[0]))
            n = int(parts[8])
        except ValueError as e:
            raise ImportRejected(f"無效整數欄位：{line[:80]!r}") from e
        if t % MIN:
            raise ImportRejected(f"開盤時間未對齊整分鐘：{t}")
        o, h, l, c = (to_fixed(parts[i]) for i in (1, 2, 3, 4))
        v, q, tbv, tbq = (to_fixed(parts[i]) for i in (5, 7, 9, 10))
        if min(o, h, l, c) <= 0:
            raise ImportRejected(f"價格必須為正：{line[:80]!r}")
        if not (l <= o <= h and l <= c <= h):
            raise ImportRejected(f"OHLC 關係不成立（Low ≤ Open/Close ≤ High）：{line[:80]!r}")
        if v < 0 or q < 0 or n < 0 or tbv < 0 or tbq < 0:
            raise ImportRejected(f"成交量不可為負：{line[:80]!r}")
        row = (t, o, h, l, c, v, q, n, tbv, tbq)
        prev = seen.get(t)
        if prev is not None:
            if prev != row:
                raise ImportRejected(f"檔內同一分鐘出現不同內容：{t}")
            continue  # 相同重複 → 去重
        seen[t] = row
        rows.append(row)
    rows.sort()
    return rows


def find_gaps_in_rows(rows: list[tuple]) -> list[tuple[int, int]]:
    """相鄰差必須 60 秒；回傳缺口 [(from, to))。"""
    gaps = []
    for a, b in zip(rows, rows[1:]):
        if b[0] - a[0] != MIN:
            gaps.append((a[0] + MIN, b[0]))
    return gaps


def _hash_rows(rows: Iterable[tuple]) -> tuple[str, int]:
    h = hashlib.sha256()
    n = 0
    for r in rows:
        h.update((",".join(map(str, r)) + "\n").encode())
        n += 1
    return h.hexdigest(), n


class Market:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._local = threading.local()
        self.write_lock = threading.Lock()
        self.generation = 0
        self._cache: dict[str, dict[int, tuple | None]] = {}
        self._cache_lock = threading.Lock()
        c = self.conn()
        c.executescript(SCHEMA)
        c.commit()

    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, isolation_level=None)
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute(f"PRAGMA journal_size_limit={config.WAL_LIMIT_BYTES}")
            self._local.c = c
        return c

    def close(self) -> None:
        c = getattr(self._local, "c", None)
        if c is not None:
            c.close()
            self._local.c = None

    def _invalidate(self) -> None:
        with self._cache_lock:
            self._cache.clear()
            self.generation += 1

    # ------------------------------------------------------------ 匯入
    def import_rows(self, rows: list[tuple], key: str, sha256: str, kind: str,
                    replace: bool = False) -> dict:
        """交易式寫入一個官方檔。失敗整檔回滾，不破壞既有正確資料。"""
        if not rows:
            raise ImportRejected("檔案沒有任何資料列")
        first, last = rows[0][0], rows[-1][0]
        gaps = find_gaps_in_rows(rows)
        with self.write_lock:
            c = self.conn()
            c.execute("BEGIN IMMEDIATE")
            try:
                existing = {
                    r[0]: r for r in c.execute(
                        "SELECT * FROM klines WHERE open_time BETWEEN ? AND ?", (first, last))
                }
                diff = [r for r in rows if r[0] in existing and existing[r[0]] != r]
                new = [r for r in rows if r[0] not in existing]
                if diff and not replace:
                    days = sorted({ymd(r[0]) for r in diff})
                    sample = "; ".join(
                        f"{r[0]}: 現存 {existing[r[0]][1:5]} ≠ 官方 {r[1:5]}" for r in diff[:3])
                    c.execute("ROLLBACK")
                    c.execute("DELETE FROM conflicts WHERE key=? AND status='pending'", (key,))
                    c.execute(
                        "INSERT INTO conflicts(key,sha256,days,rows,sample,detected_at) VALUES(?,?,?,?,?,?)",
                        (key, sha256, ",".join(days), len(diff), sample, int(time.time() * 1000)))
                    raise ImportConflict(
                        f"{key}：{len(diff)} 列與現存資料不同，已隔離，未寫入任何資料", days, len(diff))
                if diff:
                    c.executemany(
                        "UPDATE klines SET o=?,h=?,l=?,c=?,v=?,q=?,n=?,tbv=?,tbq=? WHERE open_time=?",
                        [r[1:] + (r[0],) for r in diff])
                if new:
                    c.executemany("INSERT INTO klines VALUES(?,?,?,?,?,?,?,?,?,?)", new)
                touched_days = sorted({r[0] - r[0] % DAY for r in (new + diff)})
                if new or diff:
                    self._rebuild_derived(c, {r[0] - r[0] % HOUR for r in (new + diff)}, touched_days, key)
                now = int(time.time() * 1000)
                # 未變動但首次由此來源驗證過的日，更新驗證時間
                c.execute("UPDATE days SET verified_at=? WHERE day BETWEEN ? AND ?",
                          (now, first - first % DAY, last - last % DAY))
                c.execute(
                    "INSERT OR REPLACE INTO sources(key,sha256,kind,first_ms,last_ms,rows,imported_at) VALUES(?,?,?,?,?,?,?)",
                    (key, sha256, kind, first, last, len(rows), now))
                if replace:
                    c.execute("UPDATE conflicts SET status='resolved' WHERE key=? AND status='pending'", (key,))
                c.execute("COMMIT")
            except ImportConflict:
                raise
            except BaseException:
                try:
                    c.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
        if new or diff:
            self._invalidate()
        return {
            "key": key, "rows": len(rows), "inserted": len(new), "replaced": len(diff),
            "duplicates": len(rows) - len(new) - len(diff),
            "gaps": [[a, b] for a, b in gaps], "first": first, "last": last,
            "days_changed": [ymd(d) for d in touched_days] if diff else [],
        }

    def _rebuild_derived(self, c: sqlite3.Connection, hours: set[int], days: list[int], key: str) -> None:
        for hr in sorted(hours):
            rows = c.execute(
                "SELECT * FROM klines WHERE open_time>=? AND open_time<? ORDER BY open_time",
                (hr, hr + HOUR)).fetchall()
            c.execute("DELETE FROM agg_1h WHERE open_time=?", (hr,))
            if rows:
                c.execute("INSERT INTO agg_1h VALUES(?,?,?,?,?,?,?,?,?,?,?)", _agg(hr, rows))
        now = int(time.time() * 1000)
        for d in days:
            cur = c.execute(
                "SELECT * FROM klines WHERE open_time>=? AND open_time<? ORDER BY open_time", (d, d + DAY))
            hx, n = _hash_rows(cur)
            c.execute("INSERT OR REPLACE INTO days(day,rows,hash,status,source,verified_at) VALUES(?,?,?,?,?,?)",
                      (d, n, hx, "complete" if n == 1440 else "incomplete", key, now))

    # ------------------------------------------------------------ 查詢
    def minutes(self, start: int, end: int) -> list[tuple]:
        """[start, end) 的 1m 列。呼叫端負責以 T 截斷 end。"""
        return self.conn().execute(
            "SELECT * FROM klines WHERE open_time>=? AND open_time<? ORDER BY open_time",
            (start, end)).fetchall()

    def range_hash(self, start: int, end: int) -> str:
        """[start, end) 內 1m 內容的雜湊（含列數），用於核對回測用過的行情是否改變。"""
        hx, n = _hash_rows(self.minutes(start, end))
        return f"{n}:{hx}"

    def last_close_before(self, T: int) -> tuple | None:
        """最後一根在 T 已收的 1m（open_time + 1m ≤ T）。"""
        return self.conn().execute(
            "SELECT * FROM klines WHERE open_time<=? ORDER BY open_time DESC LIMIT 1", (T - MIN,)).fetchone()

    def bounds(self) -> tuple[int, int] | None:
        # 分開查詢才能各自走主鍵索引（合併的 MIN/MAX 會掃全表）
        c = self.conn()
        lo = c.execute("SELECT MIN(open_time) FROM klines").fetchone()[0]
        if lo is None:
            return None
        return lo, c.execute("SELECT MAX(open_time) FROM klines").fetchone()[0]

    def day_info(self, start_day: int, end_day: int) -> dict[int, tuple[int, str, str]]:
        return {r[0]: (r[1], r[2], r[3]) for r in self.conn().execute(
            "SELECT day,rows,hash,status FROM days WHERE day>=? AND day<=?", (start_day, end_day))}

    def missing_minutes(self, day: int) -> list[list[int]]:
        have = [r[0] for r in self.conn().execute(
            "SELECT open_time FROM klines WHERE open_time>=? AND open_time<? ORDER BY open_time", (day, day + DAY))]
        gaps, expect = [], day
        for t in have:
            if t != expect:
                gaps.append([expect, t])
            expect = t + MIN
        if expect != day + DAY:
            gaps.append([expect, day + DAY])
        return gaps

    def coverage(self) -> dict:
        """實際覆蓋範圍、缺口、最新完整日、連續可回放區間。"""
        days = self.conn().execute("SELECT day,rows,status FROM days ORDER BY day").fetchall()
        if not days:
            return {"first": None, "last": None, "latest_complete_day": None, "ranges": [],
                    "gaps": [], "incomplete_days": [], "rows": 0}
        ranges: list[list[int]] = []  # 連續完整日區間 [start, end)
        gaps: list[dict] = []
        incomplete = []
        prev_end = None
        for d, n, st in days:
            if prev_end is not None and d > prev_end:
                gaps.append({"from": prev_end, "to": d, "kind": "missing_days"})
            if st == "complete":
                if ranges and ranges[-1][1] == d:
                    ranges[-1][1] = d + DAY
                else:
                    ranges.append([d, d + DAY])
            else:
                mm = self.missing_minutes(d)
                incomplete.append({"day": d, "rows": n, "missing": mm})
                for a, b in mm:
                    gaps.append({"from": a, "to": b, "kind": "missing_minutes"})
            prev_end = d + DAY
        b = self.bounds()
        latest_complete = max((d for d, _n, st in days if st == "complete"), default=None)
        return {
            "first": b[0], "last": b[1] + MIN, "latest_complete_day": latest_complete,
            "ranges": ranges, "gaps": gaps, "incomplete_days": incomplete,
            "rows": sum(n for _d, n, _s in days),
            "first_day_incomplete": days[0][2] != "complete",
        }

    def contiguous_end(self, start: int) -> int:
        """自 start 起連續有 1m 行情的邊界（第一個缺口的開始）。完整日以日狀態跳過。"""
        c = self.conn()
        if c.execute("SELECT 1 FROM klines WHERE open_time=?", (start,)).fetchone() is None:
            return start
        d = start - start % DAY
        t = start
        while True:
            row = c.execute("SELECT status FROM days WHERE day=?", (d,)).fetchone()
            if row is None:
                return max(t, d)
            if row[0] != "complete":
                expect = max(t, d)
                for (x,) in c.execute(
                        "SELECT open_time FROM klines WHERE open_time>=? AND open_time<? ORDER BY open_time",
                        (expect, d + DAY)):
                    if x != expect:
                        return expect
                    expect = x + MIN
                if expect < d + DAY:
                    return expect
            d += DAY
            t = d

    # ------------------------------------------------------------ 聚合
    def _aggregate(self, tf: TF, a: int, b: int, T: int) -> dict[int, tuple]:
        """聚合 [a, min(b,T)) 內的資料。只讀取 T 之前已收的 1m。"""
        end = min(b, T)
        if end <= a:
            return {}
        c = self.conn()
        src: Iterator[tuple]
        if tf.hour_aligned and end - a >= HOUR:
            hend = end - end % HOUR
            hours = c.execute(
                "SELECT * FROM agg_1h WHERE open_time>=? AND open_time<? ORDER BY open_time", (a, hend)).fetchall()
            tail = [r + (1,) for r in self.minutes(hend, end)] if hend < end else []
            src = iter(hours + tail)
        else:
            src = (r + (1,) for r in self.minutes(a, end))
        out: dict[int, list] = {}
        for r in src:
            s = tf.start(r[0])
            cur = out.get(s)
            if cur is None:
                out[s] = [s, r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], r[9], r[10]]
            else:
                if r[2] > cur[2]:
                    cur[2] = r[2]
                if r[3] < cur[3]:
                    cur[3] = r[3]
                cur[4] = r[4]
                cur[5] += r[5]; cur[6] += r[6]; cur[7] += r[7]; cur[8] += r[8]; cur[9] += r[9]
                cur[10] += r[10]
        return {k: tuple(v) for k, v in out.items()}

    def closed_bars(self, tf: TF, a: int, T: int) -> list[tuple]:
        """bucket 起點 ≥ a 且已收（bucket 終點 ≤ T）的 K。有快取；已收 K 不隨 T 改變。"""
        a = tf.start(a)
        with self._cache_lock:
            cache = self._cache.setdefault(tf.label, {})
            gen = self.generation
        starts = []
        s = a
        while tf.next(s) <= T:
            starts.append(s)
            s = tf.next(s)
        if not starts:
            return []
        missing = [s for s in starts if s not in cache]
        if missing:
            lo, hi = missing[0], tf.next(missing[-1])
            got = self._aggregate(tf, lo, hi, hi)
            with self._cache_lock:
                if gen == self.generation:
                    if len(cache) > 400_000:
                        cache.clear()
                    for s in missing:
                        cache[s] = got.get(s)
            return [x for x in (cache.get(s, got.get(s)) for s in starts) if x is not None]
        return [x for x in (cache[s] for s in starts) if x is not None]

    def forming_bar(self, tf: TF, T: int) -> tuple | None:
        """包含 T 的當根：只含 [bucket 起點, T) 已收分鐘。T 恰在邊界則無當根。"""
        s = tf.start(T)
        if s == T:
            return None
        return self._aggregate(tf, s, tf.next(s), T).get(s)

    def bars(self, tf: TF, T: int, before: int | None, limit: int) -> tuple[list[tuple], bool]:
        """回傳 open_time < before 的最多 limit 根已收 K，另加當根（若在範圍內）。"""
        limit = max(1, min(limit, 2000))
        cut = T if before is None else min(before, T)
        # 最後一根已收 K 的起點
        s = tf.start(cut - 1) if cut > 0 else 0
        if tf.next(s) > T or (before is not None and s >= before):
            s = tf.prev(s)
        end_start = s
        a = end_start
        for _ in range(limit - 1):
            a = tf.prev(a)
        closed = [x for x in self.closed_bars(tf, a, T) if x[0] <= end_start]
        out = list(closed)
        f = self.forming_bar(tf, T)
        if f is not None and (before is None or f[0] < before):
            out.append(f)
        first = self.bounds()
        has_more = bool(first and first[0] < a)
        return out, has_more


def _agg(start: int, rows: list[tuple]) -> tuple:
    return (
        start, rows[0][1], max(r[2] for r in rows), min(r[3] for r in rows), rows[-1][4],
        sum(r[5] for r in rows), sum(r[6] for r in rows), sum(r[7] for r in rows),
        sum(r[8] for r in rows), sum(r[9] for r in rows), len(rows),
    )


def wilder_rsi(closes: list[int], period: int) -> list[float | None]:
    """Wilder RSI。回傳與 closes 等長；前 period 根為 None。"""
    out: list[float | None] = [None] * len(closes)
    if len(closes) <= period:
        return out
    g = l = 0.0
    for i in range(1, period + 1):
        d = closes[i] - closes[i - 1]
        if d > 0:
            g += d
        else:
            l -= d
    g /= period
    l /= period
    out[period] = _rsi(g, l)
    for i in range(period + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        g = (g * (period - 1) + (d if d > 0 else 0)) / period
        l = (l * (period - 1) + (-d if d < 0 else 0)) / period
        out[i] = _rsi(g, l)
    return out


def _rsi(g: float, l: float) -> float:
    if l == 0:
        return 100.0 if g > 0 else 50.0
    return round(100 - 100 / (1 + g / l), 4)


RSI_BLOCK = 512


def rsi_for_bars(market: Market, tf: TF, period: int, bars: list[tuple], T: int,
                 provisional: bool) -> list[float | None]:
    """對 bars（已收 K + 可能的當根）計算 RSI。

    穩定起點：每根 K 的值只由它所屬的固定區塊（512 根）及區塊前 50×period 根暖機決定，
    與請求視窗無關，因此向左載入前後數值完全一致。當根為暫算，不寫入平滑序列。
    """
    if not bars or period < 2:
        return [None] * len(bars)
    warm = 50 * period
    values: dict[int, float | None] = {}
    last_state: dict[int, tuple[float, float, int]] = {}
    closed = [b for b in bars if tf.next(b[0]) <= T]
    if tf.kind == "month":
        blocks = {0: closed}
    else:
        span = tf.ms * RSI_BLOCK
        off = 0 if tf.kind == "fixed" else 4 * DAY
        blocks = {}
        for b in closed:
            blocks.setdefault((b[0] - off) // span, []).append(b)
    forming = bars[-1] if bars and tf.next(bars[-1][0]) > T else None
    need_blocks = set(blocks)
    if forming is not None and tf.kind != "month":
        need_blocks.add((forming[0] - (0 if tf.kind == "fixed" else 4 * DAY)) // (tf.ms * RSI_BLOCK))
    elif forming is not None:
        need_blocks.add(0)
    for k in need_blocks:
        if tf.kind == "month":
            anchor = 0
            end = T
        else:
            off = 0 if tf.kind == "fixed" else 4 * DAY
            bstart = k * tf.ms * RSI_BLOCK + off
            anchor = bstart - warm * tf.ms
            end = min(T, bstart + tf.ms * RSI_BLOCK)
        series = market.closed_bars(tf, max(anchor, 0), end)
        closes = [b[4] for b in series]
        rs = wilder_rsi(closes, period)
        for b, r in zip(series, rs):
            values[(k, b[0])] = r  # type: ignore[index]
        if forming is not None and series and len(closes) > period:
            # 重算平滑狀態以供當根暫算（不寫回序列）
            g = l = 0.0
            for i in range(1, period + 1):
                d = closes[i] - closes[i - 1]
                g, l = (g + d, l) if d > 0 else (g, l - d)
            g /= period; l /= period
            for i in range(period + 1, len(closes)):
                d = closes[i] - closes[i - 1]
                g = (g * (period - 1) + (d if d > 0 else 0)) / period
                l = (l * (period - 1) + (-d if d < 0 else 0)) / period
            last_state[k] = (g, l, closes[-1])
    out: list[float | None] = []
    for b in bars:
        if forming is not None and b is forming:
            if not provisional:
                out.append(None)
                continue
            k = 0 if tf.kind == "month" else (b[0] - (0 if tf.kind == "fixed" else 4 * DAY)) // (tf.ms * RSI_BLOCK)
            st = last_state.get(k)
            if st is None:
                out.append(None)
            else:
                g, l, pc = st
                d = b[4] - pc
                g2 = (g * (period - 1) + (d if d > 0 else 0)) / period
                l2 = (l * (period - 1) + (-d if d < 0 else 0)) / period
                out.append(_rsi(g2, l2))
            continue
        k = 0 if tf.kind == "month" else (b[0] - (0 if tf.kind == "fixed" else 4 * DAY)) // (tf.ms * RSI_BLOCK)
        out.append(values.get((k, b[0])))
    return out
