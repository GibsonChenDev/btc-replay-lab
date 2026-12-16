"""時段工具與關鍵價位（規格 §4）。全部以後端的 T 截斷：時段中只用已知高低。"""
from __future__ import annotations

from datetime import date, datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

from .marketdb import SCALE, Market
from .timeutil import DAY, HOUR, MIN, parse_tf

TAIPEI = ZoneInfo("Asia/Taipei")

DEFAULT_SESSIONS = [
    {"id": "asia", "name": "Asia", "type": "range", "tz": "Asia/Tokyo", "start": "08:00", "end": "17:00",
     "enabled": True, "weekdays_only": False, "color": "#f59e0b", "opacity": 0.07},
    {"id": "london", "name": "London", "type": "range", "tz": "Europe/London", "start": "08:00", "end": "17:00",
     "enabled": True, "weekdays_only": True, "color": "#3b82f6", "opacity": 0.07},
    {"id": "newyork", "name": "New York", "type": "range", "tz": "America/New_York", "start": "08:00", "end": "17:00",
     "enabled": True, "weekdays_only": True, "color": "#22c55e", "opacity": 0.07},
    {"id": "nyse_open", "name": "NYSE Open", "type": "open", "tz": "America/New_York", "start": "09:30", "end": "09:30",
     "enabled": True, "weekdays_only": True, "color": "#22c55e", "opacity": 0.9},
    {"id": "lse_open", "name": "LSE Open", "type": "open", "tz": "Europe/London", "start": "08:00", "end": "08:00",
     "enabled": False, "weekdays_only": True, "color": "#3b82f6", "opacity": 0.9},
    {"id": "kz_asia", "name": "Asian Kill Zone", "type": "range", "tz": "America/New_York", "start": "20:00", "end": "00:00",
     "enabled": False, "weekdays_only": True, "color": "#eab308", "opacity": 0.1},
    {"id": "kz_london", "name": "London Kill Zone", "type": "range", "tz": "America/New_York", "start": "02:00", "end": "05:00",
     "enabled": False, "weekdays_only": True, "color": "#60a5fa", "opacity": 0.1},
    {"id": "kz_ny", "name": "New York Kill Zone", "type": "range", "tz": "America/New_York", "start": "07:00", "end": "10:00",
     "enabled": False, "weekdays_only": True, "color": "#4ade80", "opacity": 0.1},
    {"id": "kz_london_close", "name": "London Close Kill Zone", "type": "range", "tz": "America/New_York", "start": "10:00", "end": "12:00",
     "enabled": False, "weekdays_only": True, "color": "#c084fc", "opacity": 0.1},
]
DEFAULT_SESSION_DISPLAY = {
    "background": True, "box": True, "open_close_lines": False, "open_price_line": False,
    "hl_extend": True, "extend_mode": "day_end",  # day_end | next_session | first_touch | first_break
}
DEFAULT_LEVELS = {"pdh_pdl": True, "pwh_pwl": True, "daily_open": True, "weekly_open": True, "session_hl": True}


def _hm(s: str) -> dtime:
    h, m = s.split(":")
    t = dtime(int(h), int(m))
    return t


def _ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def validate_session(s: dict) -> dict:
    ZoneInfo(s["tz"])
    _hm(s["start"]); _hm(s["end"])
    if s.get("type") not in ("range", "open"):
        raise ValueError("時段類型無效")
    return s


def instance(s: dict, local_day: date) -> tuple[int, int] | None:
    """某當地日期開始的時段 → (start_ms, end_ms)。依歷史 IANA 時區換算。"""
    if s.get("weekdays_only") and local_day.weekday() >= 5:
        return None  # 依當地開始日排除週末
    tz = ZoneInfo(s["tz"])
    st = datetime.combine(local_day, _hm(s["start"]), tzinfo=tz)
    if s.get("type") == "open":
        return _ms(st), _ms(st)
    en_t = _hm(s["end"])
    en_day = local_day if en_t > _hm(s["start"]) else local_day + timedelta(days=1)
    en = datetime.combine(en_day, en_t, tzinfo=tz)
    return _ms(st), _ms(en)


def instances_between(s: dict, a: int, b: int) -> list[tuple[int, int]]:
    """與 [a, b) 相交（或開始於其中）的時段。"""
    tz = ZoneInfo(s["tz"])
    d0 = datetime.fromtimestamp(a / 1000, tz).date() - timedelta(days=2)
    d1 = datetime.fromtimestamp(b / 1000, tz).date() + timedelta(days=1)
    out = []
    d = d0
    while d <= d1:
        inst = instance(s, d)
        if inst and inst[0] < b and (inst[1] > a or inst[0] >= a):
            out.append(inst)
        d += timedelta(days=1)
    return out


def local_day_end(s: dict, end_ms: int) -> int:
    """「當日結束」：結束時刻當地日期的下一個零點；恰在零點結束則不延伸。"""
    tz = ZoneInfo(s["tz"])
    e = datetime.fromtimestamp(end_ms / 1000, tz)
    if e.hour == 0 and e.minute == 0 and e.second == 0:
        return end_ms
    nxt = datetime.combine(e.date() + timedelta(days=1), dtime(0, 0), tzinfo=tz)
    return _ms(nxt)


def next_instance_start(s: dict, start_ms: int) -> int:
    tz = ZoneInfo(s["tz"])
    d = datetime.fromtimestamp(start_ms / 1000, tz).date()
    for i in range(1, 10):
        inst = instance(s, d + timedelta(days=i))
        if inst:
            return inst[0]
    return start_ms + 7 * DAY


def first_cross(market: Market, start: int, T: int, level: int, side: str, strict: bool,
                horizon: int = 30 * DAY) -> int | None:
    """自 start 起第一根觸及（含相等）或嚴格突破 level 的 1m 開盤時間；只看 T 之前已收分鐘。"""
    end = min(T, start + horizon)
    if end <= start:
        return None
    col = "h" if side == "high" else "l"
    op = (">" if strict else ">=") if side == "high" else ("<" if strict else "<=")

    def scan_min(a: int, b: int) -> int | None:
        if b <= a:
            return None
        r = market.conn().execute(
            f"SELECT open_time FROM klines WHERE open_time>=? AND open_time<? AND {col} {op} ? ORDER BY open_time LIMIT 1",
            (a, b, level)).fetchone()
        return r[0] if r else None

    h0 = min(end, start + (-start) % HOUR)
    x = scan_min(start, h0)
    if x is not None:
        return x
    h1 = end - end % HOUR
    if h1 > h0:
        r = market.conn().execute(
            f"SELECT open_time FROM agg_1h WHERE open_time>=? AND open_time<? AND {col} {op} ? ORDER BY open_time LIMIT 1",
            (h0, h1, level)).fetchone()
        if r:
            return scan_min(r[0], r[0] + HOUR)
    return scan_min(max(h0, h1), end)


_cache: dict = {}
_cache_gen = -1


def session_view(market: Market, s: dict, display: dict, a: int, b: int, T: int) -> list[dict]:
    """[a,b) 內已開始的時段及其在 T 已知的開盤價 / 高低 / 延伸終點。"""
    global _cache_gen
    if _cache_gen != market.generation:
        _cache.clear()
        _cache_gen = market.generation
    out = []
    mode = display.get("extend_mode", "day_end")
    for st, en in instances_between(s, a, min(b, T)):
        if st >= T:
            continue  # 尚未開始的時段不顯示
        item: dict = {"id": s["id"], "name": s["name"], "type": s["type"], "start": st, "end": en,
                      "color": s.get("color"), "opacity": s.get("opacity"), "closed": en <= T}
        if s["type"] == "open":
            r = market.minutes(st, st + MIN) if st + MIN <= T else []
            item["open"] = r[0][1] / SCALE if r else None
            out.append(item)
            continue
        vis_end = min(en, T)
        key = (s["tz"], st, en)
        cached = _cache.get(key) if en <= T else None
        if cached is None:
            rows = market.minutes(st, vis_end)
            if rows:
                hi = max(r[2] for r in rows); lo = min(r[3] for r in rows)
                hi_t = next(r[0] for r in rows if r[2] == hi); lo_t = next(r[0] for r in rows if r[3] == lo)
                cached = (rows[0][1], hi, lo, hi_t, lo_t, len(rows) == (vis_end - st) // MIN)
            else:
                cached = (None, None, None, None, None, False)
            if en <= T:
                _cache[key] = cached
        o, hi, lo, hi_t, lo_t, complete = cached
        item.update(open=o / SCALE if o is not None else None, high=hi / SCALE if hi is not None else None,
                    low=lo / SCALE if lo is not None else None, high_t=hi_t, low_t=lo_t, complete=complete)
        if en <= T and hi is not None:
            # 高低點延伸線：時段結束才固定，從時段結束後開始判斷
            if mode == "day_end":
                e_hi = e_lo = local_day_end(s, en)
            elif mode == "next_session":
                e_hi = e_lo = next_instance_start(s, st)
            else:
                strict = mode == "first_break"
                res = []
                for side, lvl in (("high", hi), ("low", lo)):
                    ck = (key, mode, side)
                    x = _cache.get(ck)
                    if x is None:
                        x = first_cross(market, en, T, lvl, side, strict)
                        if x is not None:
                            _cache[ck] = x
                    res.append(x)
                e_hi, e_lo = res
            # 延伸終點不得超過 T（未來尚未發生）
            item["ext_high_end"] = min(e_hi, T) if e_hi is not None else T
            item["ext_low_end"] = min(e_lo, T) if e_lo is not None else T
            item["ext_high_open"] = e_hi is None or e_hi > T
            item["ext_low_open"] = e_lo is None or e_lo > T
        out.append(item)
    return out


def session_boundaries(sessions: list[dict], a: int, b: int) -> dict[int, list[str]]:
    """(a, b] 內的時段起訖時刻 → 事件名稱，用於「時段起訖」暫停。"""
    out: dict[int, list[str]] = {}
    for s in sessions:
        if not s.get("enabled"):
            continue
        for st, en in instances_between(s, a - DAY, b + MIN):
            if a < st <= b:
                out.setdefault(st, []).append(f"{s['name']} 開始")
            if s["type"] == "range" and a < en <= b:
                out.setdefault(en, []).append(f"{s['name']} 結束")
    return out


def levels(market: Market, a: int, b: int, T: int) -> dict:
    """PDH/PDL、PWH/PWL、Daily Open、Weekly Open。日週跟隨 UTC；前日與前週只用已收完整區間。"""
    out = {"days": [], "weeks": []}
    for label, key, span in (("1D", "days", DAY), ("1W", "weeks", 7 * DAY)):
        tf = parse_tf(label)
        s0 = tf.prev(tf.start(max(a, 0)))
        bars = {x[0]: x for x in market.closed_bars(tf, s0, T)}
        s = tf.start(max(a, 0))
        while s < min(b, T):
            e = tf.next(s)
            item = {"start": s, "end": e, "prev_high": None, "prev_low": None, "open": None, "prev_complete": False}
            pb = bars.get(tf.prev(s))
            if pb is not None:
                full = pb[10] == span // MIN
                item.update(prev_high=pb[2] / SCALE, prev_low=pb[3] / SCALE, prev_complete=full)
                if not full:  # 不完整的前日 / 前週不作為正式價位
                    item.update(prev_high=None, prev_low=None)
            if s + MIN <= T:  # 開盤價在首根 1m 可見後才顯示
                r = market.minutes(s, s + MIN)
                if r:
                    item["open"] = r[0][1] / SCALE
            out[key].append(item)
            s = e
    return out


def taipei_to_ms(local: str) -> int:
    """'YYYY-MM-DDTHH:MM'（Asia/Taipei）→ UTC 毫秒。"""
    dt = datetime.strptime(local[:16], "%Y-%m-%dT%H:%M").replace(tzinfo=TAIPEI)
    return _ms(dt)


def taipei_date(ms: int) -> date:
    return datetime.fromtimestamp(ms / 1000, TAIPEI).date()


def utc_iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M")
