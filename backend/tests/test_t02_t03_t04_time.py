"""T02、T03、T04：時間契約、聚合、禁止 look-ahead。"""
import json

import pytest

from brl import reports
from brl.marketdb import SCALE, wilder_rsi
from brl.timeutil import DAY, HOUR, TimeframeError, parse_tf
from conftest import MIN, bar, ms, wave

D0 = ms("2024-03-04 00:00")   # 週一


def closes(k):
    return [b[4] for b in k["bars"]]


# ------------------------------------------------------------------ T02
def test_t02_forming_bar_next_bar_and_fixed_step(env):
    env.load(wave(D0 - 3 * DAY, 5 * 1440))
    T = ms("2024-03-05 07:07")          # 台北 15:07
    bt = env.backtest(T)
    bid = bt["id"]
    k = env.svc.klines(bid, "15m", None, 300, 14, True)
    last = k["bars"][-1]
    assert k["forming"] and last[0] == ms("2024-03-05 07:00")
    mins = env.market.minutes(ms("2024-03-05 07:00"), T)
    assert len(mins) == 7                                             # 當根僅有七分鐘
    assert last[5] == pytest.approx(sum(r[5] for r in mins) / SCALE)  # Volume 只累加已知量
    assert last[2] == max(r[2] for r in mins) / SCALE and last[4] == mins[-1][4] / SCALE
    # 後端絕不回傳 T 之後的任何 K
    for tf in ("1m", "3m", "15m", "1H", "4H", "1D", "1W", "1M", "7m"):
        kk = env.svc.klines(bid, tf, None, 500, 14, True)
        assert all(b[0] < T for b in kk["bars"]) and kk["T"] == T
    r = env.adv(bid, next_bar_tf="15m")
    assert r["T"] == ms("2024-03-05 07:15") and r["advanced"] == 8    # Next Bar → 15:15
    bt2 = env.backtest(T)
    r2 = env.adv(bt2["id"], minutes=15)
    assert r2["T"] == ms("2024-03-05 07:22")                          # 固定 +15m → 15:22


def test_t02_four_charts_and_rsi_in_sync(env):
    rows = wave(D0 - 20 * DAY, 22 * 1440, seed=3)
    env.load(rows)
    T = ms("2024-03-05 07:07")
    bid = env.backtest(T)["id"]
    env.adv(bid, minutes=3)
    T = T + 3 * MIN
    ks = {tf: env.svc.klines(bid, tf, None, 300, 14, True) for tf in ("1m", "15m", "1H", "4H")}
    last_1m_close = ks["1m"]["bars"][-1][4]
    for tf, k in ks.items():
        assert k["T"] == T and k["bars"][-1][4] == last_1m_close     # 四圖同一 T、同一最新價
        # RSI 與獨立重算一致（已收用 Wilder 全歷史；當根為暫算）
        tfo = parse_tf(tf)
        full = [b for b in env.market.closed_bars(tfo, 0, T)]
        ref = wilder_rsi([b[4] for b in full], 14)
        by_t = {b[0]: r for b, r in zip(full, ref)}
        for b in k["bars"]:
            if tfo.next(b[0]) <= T and by_t.get(b[0]) is not None:
                assert b[6] == pytest.approx(by_t[b[0]], abs=1e-3)
    live = env.svc.klines(bid, "15m", None, 5, 14, True)["bars"][-1][6]
    closed_only = env.svc.klines(bid, "15m", None, 5, 14, False)["bars"][-1][6]
    assert live is not None and closed_only is None                   # 可選即時暫算或只顯示收盤值


# ------------------------------------------------------------------ T03
def test_t03_future_data_cannot_change_anything_visible(make_env):
    T0 = ms("2024-03-05 07:07")
    T = T0 + 90 * MIN
    base = wave(D0 - 10 * DAY, 14 * 1440, seed=1)
    past = [r for r in base if r[0] < T]
    fut_a = [r for r in base if r[0] >= T]
    fut_b = [bar(r[0], 500, 900, 10, 700, 99) for r in fut_a]         # T 之後完全不同的行情
    outs = []
    for name, fut in (("a", fut_a), ("b", fut_b)):
        e = make_env(name)
        e.load(past + fut)
        bid = e.backtest(T0, mode="formal", initial="100000")["id"]
        e.pause(bid, limit_fill=False, sl=False, tp=False, partial_close=False, alert=False, stop_price=False)
        lc = float(e.svc.snapshot(bid)["last_close"])
        e.op(bid, "place_order", {"side": "long", "order_type": "limit", "qty": "1", "limit": str(lc - 1),
                                  "sl": str(lc - 6), "tp": str(lc + 4)})
        e.op(bid, "add_alert", {"price": str(lc + 2)})
        e.op(bid, "draw_put", {"drawing": {"id": "r1", "type": "rect", "points": [{"t": T0, "p": lc}, {"t": T0 + 20 * MIN, "p": lc + 3}], "color": "#fff", "width": 1}})
        e.adv(bid, minutes=45)
        snap = e.svc.snapshot(bid)
        if snap["position"] is None and snap["entry_order"] is None:
            e.op(bid, "place_order", {"side": "short", "order_type": "market", "qty": "2"})
        e.adv(bid, minutes=45)
        snap = e.svc.snapshot(bid)
        assert snap["T"] == T
        res = {"snap": {k: snap[k] for k in ("T", "balance", "equity", "unrealized", "position", "entry_order",
                                             "reduce_orders", "alerts", "trades", "events", "drawings", "last_close")}}
        for tf in ("1m", "5m", "15m", "1H", "4H", "1D", "1W", "1M", "45m"):
            k = e.svc.klines(bid, tf, None, 400, 14, True)
            res["k" + tf] = k["bars"]
        res["sessions"] = e.svc.session_data(bid, T - 5 * DAY, T + 5 * DAY)
        rep = reports.build(e.svc, {"mode": "formal"})
        res["report"] = {"summary": rep["summary"], "curves": [b["curve"] for b in rep["backtests"]]}
        outs.append(json.dumps(res, sort_keys=True, default=str))
    assert outs[0] == outs[1]     # T 時全部可見值、指標、繪圖輔助、訂單與績效完全一致


def test_t03_engine_only_sees_orders_placed_before_the_minute(env):
    # 在 T 送單不得拿已看完的 K 回填：T 之前那根 L=90 觸及限價 95，但委託在其後才送出
    T = ms("2024-03-05 07:00")
    rows = [bar(T - 2 * MIN, 100, 100, 100, 100), bar(T - MIN, 100, 100, 90, 100),
            bar(T, 100, 101, 99, 100), bar(T + MIN, 100, 100, 94, 96)]
    env.load(rows)
    bid = env.backtest(T)["id"]
    env.pause(bid, limit_fill=False)
    env.op(bid, "place_order", {"side": "long", "order_type": "limit", "qty": "1", "limit": "95"})
    r = env.adv(bid, minutes=1)
    assert r["position"] is None            # [T, T+1m) 的 Low=99 未觸及
    r = env.adv(bid, minutes=1)
    assert r["position"]["entry_price"] == "95" and r["position"]["entry_T"] == T + MIN


# ------------------------------------------------------------------ T04
def test_t04_day_week_month_boundaries():
    d, w, m = parse_tf("1D"), parse_tf("1W"), parse_tf("1M")
    # 台北 08:00 換日（= UTC 00:00）
    assert d.start(ms("2024-03-05 23:59")) == ms("2024-03-05 00:00")
    assert d.start(ms("2024-03-06 00:00")) == ms("2024-03-06 00:00")
    # 週一台北 08:00 換週（= 週一 UTC 00:00）；2024-03-04 為週一
    assert w.start(ms("2024-03-10 23:59")) == ms("2024-03-04 00:00")
    assert w.start(ms("2024-03-11 00:00")) == ms("2024-03-11 00:00")
    assert w.next(ms("2024-03-04 00:00")) == ms("2024-03-11 00:00")
    # 跨月與閏日
    assert m.start(ms("2024-02-29 23:59")) == ms("2024-02-01 00:00")
    assert m.next(ms("2024-02-01 00:00")) == ms("2024-03-01 00:00")
    assert (m.next(ms("2024-02-01 00:00")) - ms("2024-02-01 00:00")) // DAY == 29
    assert (m.next(ms("2023-02-01 00:00")) - ms("2023-02-01 00:00")) // DAY == 28
    assert m.next(ms("2024-12-01 00:00")) == ms("2025-01-01 00:00")
    assert m.prev(ms("2024-03-01 00:00")) == ms("2024-02-01 00:00")
    # 自訂週期以 UTC 1970-01-01 為錨點；拒絕無效值
    assert parse_tf("90m").start(ms("2024-03-05 07:07")) % (90 * MIN) == 0
    assert parse_tf("3D").start(ms("2024-03-05 07:07")) % (3 * DAY) == 0
    assert parse_tf("2h").label == "2H" and parse_tf("1M").kind == "month" and parse_tf("1m").ms == MIN
    for bad in ("0m", "2W", "3M", "abc", "", "1.5H", "-5m", "999999D", "1mo"):
        with pytest.raises(TimeframeError):
            parse_tf(bad)


def test_t04_aggregation_across_leap_day_and_month(env):
    start = ms("2024-02-26 00:00")      # 週一
    rows = wave(start, 9 * 1440, seed=5)  # 到 2024-03-05
    env.load(rows)
    T = ms("2024-03-05 00:00")
    by_day = {}
    for r in rows:
        by_day.setdefault(r[0] - r[0] % DAY, []).append(r)
    dbars = env.market.closed_bars(parse_tf("1D"), start, T)
    assert [b[0] for b in dbars] == sorted(by_day)[:8]
    assert ms("2024-02-29 00:00") in [b[0] for b in dbars]            # 閏日自成一根
    for b in dbars:
        src = by_day[b[0]]
        assert b[1] == src[0][1] and b[4] == src[-1][4]               # 首 Open、末 Close
        assert b[2] == max(r[2] for r in src) and b[3] == min(r[3] for r in src)
        assert b[5] == sum(r[5] for r in src) and b[6] == sum(r[6] for r in src)
        assert b[7] == sum(r[7] for r in src) and b[8] == sum(r[8] for r in src) and b[10] == 1440
    wk = env.market.closed_bars(parse_tf("1W"), start, T)
    assert [b[0] for b in wk] == [ms("2024-02-26 00:00")] and wk[0][10] == 7 * 1440
    mo = env.market.closed_bars(parse_tf("1M"), start, T)
    feb = [r for r in rows if r[0] < ms("2024-03-01 00:00")]
    assert mo[0][0] == ms("2024-02-01 00:00") and mo[0][10] == len(feb) == 4 * 1440
    assert mo[0][5] == sum(r[5] for r in feb)
    # 當月當根：只含 T 之前
    f = env.market.forming_bar(parse_tf("1M"), ms("2024-03-02 05:30"))
    assert f[0] == ms("2024-03-01 00:00") and f[10] == 1440 + 330
    # 4H 經小時快取與直接由 1m 聚合一致
    h4 = env.market.closed_bars(parse_tf("4H"), start, T)
    direct = env.market._aggregate(parse_tf("240m"), start, T, T)
    assert [tuple(b) for b in h4] == [direct[k] for k in sorted(direct)]
    assert parse_tf("4H").ms == 4 * HOUR


def test_history_limits_and_left_paging(env):
    env.load(wave(D0, 2 * 1440))
    bid = env.backtest(D0 + 1440 * MIN + 30 * MIN)["id"]
    k = env.svc.klines(bid, "1m", None, 300, None, True)
    assert len(k["bars"]) == 300 and k["has_more"]            # 最多 300 根已收（恰在邊界，無當根）
    k2 = env.svc.klines(bid, "1m", k["bars"][0][0], 300, None, True)
    assert k2["bars"][-1][0] == k["bars"][0][0] - MIN
    k3 = env.svc.klines(bid, "1m", D0 + 10 * MIN, 300, None, True)
    assert len(k3["bars"]) == 10 and not k3["has_more"]       # 上市前不補造
