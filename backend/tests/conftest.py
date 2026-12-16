"""測試共用工具。此處的合成行情只用於測試，正式產品一律使用真實官方資料。"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest

from brl import config
from brl.marketdb import SCALE, Market
from brl.service import Service

MIN = 60_000
DAY = 86_400_000

# 雲端測試環境連不到 data.binance.vision，但可連到其背後同一個官方 S3 儲存桶
os.environ.setdefault("BRL_BASE_URL", os.environ.get("BRL_TEST_BASE_URL", config.BASE_URL))


def ms(s: str) -> int:
    """'2024-03-05 07:07' (UTC) → ms"""
    return int(datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp() * 1000)


def fx(x: float | int | str) -> int:
    return round(float(x) * SCALE)


def bar(t: int, o, h, l, c, v=10.0) -> tuple:
    return (t, fx(o), fx(h), fx(l), fx(c), fx(v), fx(float(v) * float(c)), 5, fx(float(v) / 2), fx(float(v) * float(c) / 2))


def wave(start: int, n: int, base: float = 100.0, amp: float = 5.0, seed: int = 0) -> list[tuple]:
    """決定性的鋸齒行情，價格在 base±amp 之間。"""
    out = []
    prev = base
    for i in range(n):
        k = (i * 7 + seed * 13) % 40
        c = base + amp * ((k if k < 20 else 40 - k) - 10) / 10
        o = prev
        h = max(o, c) + 0.3 + ((i * 3 + seed) % 5) * 0.1
        l = min(o, c) - 0.3 - ((i * 5 + seed) % 4) * 0.1
        out.append(bar(start + i * MIN, o, h, l, c, 1 + (i % 9)))
        prev = c
    return out


class Env:
    def __init__(self, root: Path):
        self.paths = config.Paths(root)
        self.paths.ensure()
        self.market = Market(self.paths.market_db)
        self.svc = Service(self.paths.user_db, self.market)
        self.n = 0

    def load(self, rows: list[tuple], key: str | None = None, replace: bool = False) -> dict:
        self.n += 1
        return self.market.import_rows(sorted(rows), key or f"test/{self.n}", "0" * 64, "test", replace=replace)

    def backtest(self, T: int, mode: str = "practice", initial: str = "1000", fee: str = "0", slip: str = "0",
                 days: int | None = None, leverage: str = "1") -> dict:
        from brl import sessions
        from datetime import datetime as dt
        acc = self.svc.accounts()[0]["id"]
        ver = self.svc.strategies()[0]["versions"][-1]["id"]
        local = dt.fromtimestamp(T / 1000, sessions.TAIPEI).strftime("%Y-%m-%dT%H:%M")
        return self.svc.create_backtest({"mode": mode, "account_id": acc, "strategy_version_id": ver,
                                         "initial": initial, "fee_bps": fee, "slip_bps": slip, "leverage": leverage, "days": days,
                                         "select": {"kind": "datetime", "datetime": local}})

    def op(self, bid: str, typ: str, payload: dict | None = None, op_id: str | None = None) -> dict:
        v = self.svc.snapshot(bid)["state_version"]
        return self.svc.apply_op(bid, {"type": typ, "payload": payload or {}, "op_id": op_id or uuid.uuid4().hex,
                                       "state_version": v})

    def adv(self, bid: str, **kw) -> dict:
        v = self.svc.snapshot(bid)["state_version"]
        return self.svc.advance(bid, {"state_version": v, **kw})

    def pause(self, bid: str, **flags) -> None:
        from brl.service import DEFAULT_PAUSE
        self.svc.set_config(bid, {"pause": {**DEFAULT_PAUSE, **flags}})


@pytest.fixture
def env(tmp_path) -> Env:
    return Env(tmp_path / "data")


@pytest.fixture
def make_env(tmp_path):
    made = []

    def _make(name: str) -> Env:
        e = Env(tmp_path / name)
        made.append(e)
        return e
    return _make


def scripted(start: int, bars: list[tuple[float, float, float, float]], lead: int = 3, lead_px: float = 100.0) -> list[tuple]:
    """lead 根平盤（價格 lead_px）後接指定的 OHLC 序列。回傳列；第一根指定 K 開在 start。"""
    rows = [bar(start - (lead - i) * MIN, lead_px, lead_px, lead_px, lead_px) for i in range(lead)]
    rows += [bar(start + i * MIN, *b) for i, b in enumerate(bars)]
    return rows
