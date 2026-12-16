"""時間契約：一律 UTC 毫秒、左閉右開。"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

MIN = 60_000
HOUR = 3_600_000
DAY = 86_400_000
WEEK = 7 * DAY
WEEK_ANCHOR = 4 * DAY  # 1970-01-05 為週一

_TF_RE = re.compile(r"^(\d{1,5})([mHhDdWwM])$")


class TimeframeError(ValueError):
    pass


@dataclass(frozen=True)
class TF:
    label: str
    kind: str  # fixed | week | month
    ms: int  # fixed/week 的長度；month 為 0

    @property
    def hour_aligned(self) -> bool:
        return self.kind != "fixed" or self.ms % HOUR == 0

    def start(self, t: int) -> int:
        if self.kind == "fixed":
            return t - t % self.ms
        if self.kind == "week":
            return (t - WEEK_ANCHOR) // WEEK * WEEK + WEEK_ANCHOR
        d = datetime.fromtimestamp(t / 1000, tz=timezone.utc)
        return int(datetime(d.year, d.month, 1, tzinfo=timezone.utc).timestamp() * 1000)

    def next(self, start: int) -> int:
        if self.kind in ("fixed", "week"):
            return start + self.ms
        d = datetime.fromtimestamp(start / 1000, tz=timezone.utc)
        y, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
        return int(datetime(y, m, 1, tzinfo=timezone.utc).timestamp() * 1000)

    def prev(self, start: int) -> int:
        return self.start(start - 1)


def parse_tf(label: str) -> TF:
    """標準與自訂週期。小寫 m = 分鐘，大寫 M = 曆月（僅 1M）。"""
    m = _TF_RE.match(label or "")
    if not m:
        raise TimeframeError(f"無效週期：{label!r}")
    n, u = int(m.group(1)), m.group(2)
    if n <= 0:
        raise TimeframeError("週期必須為正整數")
    if u == "M":
        if n != 1:
            raise TimeframeError("月週期僅支援 1M")
        return TF("1M", "month", 0)
    if u in "Ww":
        if n != 1:
            raise TimeframeError("週週期僅支援 1W")
        return TF("1W", "week", WEEK)
    if u == "m":
        ms, lab = n * MIN, f"{n}m"
    elif u in "Hh":
        ms, lab = n * HOUR, f"{n}H"
    else:
        ms, lab = n * DAY, f"{n}D"
    if ms > 365 * DAY:
        raise TimeframeError("週期過長")
    return TF(lab, "fixed", ms)


def day_start(t: int) -> int:
    return t - t % DAY


def iso(t: int | None) -> str | None:
    if t is None:
        return None
    return datetime.fromtimestamp(t / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ymd(t: int) -> str:
    return datetime.fromtimestamp(t / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


def from_ymd(s: str) -> int:
    d = datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return int(d.timestamp() * 1000)
