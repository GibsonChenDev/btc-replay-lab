"""T08、T11、T12：撮合邊界與帳務（經由完整服務層：下單 → 推進 → 報表）。"""
from decimal import Decimal as D

import pytest

from brl import reports
from brl.service import ApiError
from conftest import MIN, ms, scripted

T0 = ms("2024-05-06 03:00")
FLAT = (100, 100, 100, 100)


def run(env, bars, orders, *, fee="0", slip="0", initial="1000", lead_px=100.0):
    """orders: {分鐘索引: [(op, payload)]}，在該根 K 開盤前（T = T0 + i 分）送出。"""
    env.load(scripted(T0, bars, lead_px=lead_px))
    bt = env.backtest(T0, initial=initial, fee=fee, slip=slip)
    env.pause(bt["id"], limit_fill=False, sl=False, tp=False, partial_close=False)
    for i in range(len(bars)):
        for typ, payload in orders.get(i, []):
            env.op(bt["id"], typ, payload)
        env.adv(bt["id"], minutes=1)
    return env.svc.snapshot(bt["id"])


def long_mkt(qty="1", sl=None, tp=None):
    return ("place_order", {"side": "long", "order_type": "market", "qty": qty, "sl": sl, "tp": tp})


def short_mkt(qty="1", sl=None, tp=None):
    return ("place_order", {"side": "short", "order_type": "market", "qty": qty, "sl": sl, "tp": tp})


# ------------------------------------------------------------------ T08
def test_t08_existing_long_both_hit_is_sl_with_tp_alt(env):
    s = run(env, [FLAT, (100, 105, 97, 101)], {0: [long_mkt(sl="98", tp="104")]})
    t = s["trades"][0]
    assert t["entry_price"] == "100" and t["net"] == "-2"          # 主結果 −2
    assert t["alt_net"] == "4" and t["uncertain"] is True           # 對照 +4、順序不明
    assert s["balance"] == "998"                                    # 帳戶只扣 2，對照不入帳
    rep = reports.build(env.svc, {"mode": "practice"})["summary"]
    assert rep["uncertain_trades"] == 1 and rep["net_pnl"] == "-2" and rep["optimistic_net"] == "4"
    assert rep["unestimated_trades"] == 0


def test_t08_short_mirror(env):
    s = run(env, [FLAT, (100, 103, 95, 99)], {0: [short_mkt(sl="102", tp="96")]})
    t = s["trades"][0]
    assert t["net"] == "-2" and t["alt_net"] == "4" and t["uncertain"]
    assert s["balance"] == "998"


def test_t08_gap_through_sl_uses_worse_open(env):
    # 多單 SL 98，下一根跳空開在 95：以較差的開盤價成交，且先於任何 TP 判斷
    s = run(env, [FLAT, (95, 106, 94, 105)], {0: [long_mkt(sl="98", tp="104")]})
    t = s["trades"][0]
    assert t["exits"][0]["price"] == "95" and t["exits"][0]["at_open"] is True
    assert t["net"] == "-5" and t["alt_net"] is None and t["uncertain"] is False


def test_t08_gap_through_tp_fills_at_better_open(env):
    s = run(env, [FLAT, (107, 108, 106, 107)], {0: [long_mkt(sl="98", tp="104")]})
    assert s["trades"][0]["exits"][0]["price"] == "107" and s["trades"][0]["net"] == "7"


def test_t08_short_gap_sl(env):
    s = run(env, [FLAT, (104, 105, 90, 91)], {0: [short_mkt(sl="102", tp="96")]})
    assert s["trades"][0]["exits"][0]["price"] == "104" and s["trades"][0]["net"] == "-4"


def test_t08_same_bar_entry_and_exit_market(env):
    # 市價於開盤 100 進場，同根 L=97 觸 SL：開盤成交的新倉檢查本分鐘餘下區間
    s = run(env, [(100, 101, 97, 99)], {0: [long_mkt(sl="98")]})
    t = s["trades"][0]
    assert t["entry_T"] == T0 and t["closed_T"] == T0 and t["net"] == "-2" and not t["uncertain"]


def test_t08_partial_close_merges_into_one_trade(env):
    bars = [FLAT, (102, 102, 102, 102), FLAT, (106, 106, 106, 106)]
    s = run(env, bars, {0: [long_mkt(qty="2", sl="90")], 1: [("close_position", {"qty": "0.5"})],
                        3: [("close_position", {})]})
    assert len(s["trades"]) == 1
    t = s["trades"][0]
    assert [e["qty"] for e in t["exits"]] == ["0.5", "1.5"]
    assert D(t["net"]) == D("0.5") * 2 + D("1.5") * 6             # 1 + 9 = 10
    assert s["position"] is None and s["balance"] == "1010"
    assert t["r"] == "0.5"                                          # 風險 = |100−90|×2 = 20


def test_t08_partial_close_shrinks_protection(env):
    bars = [FLAT, FLAT, (100, 100, 97, 99)]
    s = run(env, bars, {0: [long_mkt(qty="2", sl="98")], 1: [("close_position", {"qty": "1"})]})
    t = s["trades"][0]
    assert [e["qty"] for e in t["exits"]] == ["1", "1"] and t["exits"][1]["reason"] == "sl"
    assert s["balance"] == "998"


def test_t08_fees_and_slippage(env):
    # 費率 10 bps、滑價 100 bps：市價買 100→101，停損賣 98→97.02
    s = run(env, [FLAT, (100, 100.5, 97, 99)], {0: [long_mkt(sl="98")]}, fee="10", slip="100")
    t = s["trades"][0]
    assert t["entry_price"] == "101" and t["exits"][0]["price"] == "97.02"
    fees = D("101") * D("0.001") + D("97.02") * D("0.001")
    assert D(t["net"]) == D("97.02") - D("101") - fees
    assert D(s["balance"]) == 1000 + D(t["net"])


def test_t08_limit_not_filled_no_fee(env):
    s = run(env, [FLAT, (100, 101, 99.5, 100)],
            {0: [("place_order", {"side": "long", "order_type": "limit", "qty": "1", "limit": "99"})]}, fee="10")
    assert s["balance"] == "1000" and s["entry_order"] is not None and not s["trades"]  # 未成交不得收費


def test_t08_validation(env):
    env.load(scripted(T0, [FLAT, FLAT]))
    bt = env.backtest(T0)
    bad = [
        {"side": "long", "order_type": "market", "qty": "1", "sl": "101"},           # 多單 SL 高於參考價
        {"side": "short", "order_type": "market", "qty": "1", "tp": "101"},          # 空單 TP 高於參考價
        {"side": "long", "order_type": "market", "qty": "11"},                       # 名目 1100 > 餘額 1000
        {"side": "long", "order_type": "market", "qty": "0"},
        {"side": "long", "order_type": "market", "qty": "-1"},
        {"side": "long", "order_type": "limit", "qty": "1"},                         # 限價單缺價格
        {"side": "up", "order_type": "market", "qty": "1"},
        {"side": "long", "order_type": "limit", "qty": "1", "limit": "-5"},
    ]
    for p in bad:
        with pytest.raises(ApiError):
            env.op(bt["id"], "place_order", p)
    env.op(bt["id"], *long_mkt())
    with pytest.raises(ApiError):   # 空倉最多一張待進場單
        env.op(bt["id"], *long_mkt())
    env.adv(bt["id"], minutes=1)
    with pytest.raises(ApiError):   # 首版不加碼、不對沖
        env.op(bt["id"], *short_mkt())


def test_t08_gap_invalidates_attached_sl_rejects_whole_order(env):
    # 買限價 99、SL 97；下一根跳空開在 96 → 以 96 成交會使 SL 失效：整筆拒絕，不事後移動價位
    env.load(scripted(T0, [FLAT, (96, 96.5, 95, 96)]))
    bt = env.backtest(T0)
    env.adv(bt["id"], minutes=1)
    env.op(bt["id"], "place_order", {"side": "long", "order_type": "limit", "qty": "1", "limit": "99", "sl": "97"})
    r = env.adv(bt["id"], minutes=1)
    assert r["position"] is None and r["entry_order"] is None and r["balance"] == "1000"
    assert any(e["type"] == "order_rejected" for e in r["new_events"])


# ------------------------------------------------------------------ T11
LIM_BUY = ("place_order", {"side": "long", "order_type": "limit", "qty": "1", "limit": "100", "sl": "98", "tp": "104"})
LIM_SELL = ("place_order", {"side": "short", "order_type": "limit", "qty": "1", "limit": "100", "sl": "102", "tp": "96"})


def test_t11_intrabar_limit_tp_touched_but_close_below_holds_unestimated(env):
    s = run(env, [(102, 105, 99, 101)], {0: [LIM_BUY]}, lead_px=102)
    t = s["trades"][0]
    assert s["position"] is not None and s["position"]["entry_price"] == "100"   # 主帳留倉
    assert t["uncertain"] and t["unestimated"] and t["alt_net"] is None           # 記未估
    assert s["balance"] == "1000"                                                 # 不憑空入帳


def test_t11_close_at_tp_confirms_tp(env):
    s = run(env, [(102, 105, 99, 104)], {0: [LIM_BUY]}, lead_px=102)
    t = s["trades"][0]
    assert s["position"] is None and t["net"] == "4" and t["exit_reason"] == "tp" and not t["uncertain"]


def test_t11_existing_long_gap_open_stops_at_open_without_alt(env):
    s = run(env, [FLAT, (97, 105, 96, 101)], {0: [long_mkt(sl="98", tp="104")]})
    t = s["trades"][0]
    assert t["exits"][0]["price"] == "97" and t["net"] == "-3"       # 先按 97 止損
    assert t["alt_net"] is None and not t["uncertain"]               # 不產生 TP 對照


def test_t11_intrabar_limit_sl_hit(env):
    s = run(env, [(102, 103, 97, 99)], {0: [LIM_BUY]}, lead_px=102)
    assert s["trades"][0]["net"] == "-2" and not s["trades"][0]["uncertain"]


def test_t11_intrabar_limit_sl_and_tp_both(env):
    s = run(env, [(102, 105, 97, 99)], {0: [LIM_BUY]}, lead_px=102)
    t = s["trades"][0]
    assert t["net"] == "-2" and t["alt_net"] == "4" and t["uncertain"] and not t["unestimated"]


def test_t11_short_mirror_hold(env):
    s = run(env, [(98, 101, 95, 99)], {0: [LIM_SELL]}, lead_px=98)
    t = s["trades"][0]
    assert s["position"]["side"] == "short" and t["unestimated"] and s["balance"] == "1000"


def test_t11_short_mirror_confirm_tp(env):
    s = run(env, [(98, 101, 95, 96)], {0: [LIM_SELL]}, lead_px=98)
    assert s["position"] is None and s["trades"][0]["net"] == "4" and not s["trades"][0]["uncertain"]


def test_t11_short_existing_gap(env):
    s = run(env, [FLAT, (103, 104, 95, 99)], {0: [short_mkt(sl="102", tp="96")]})
    t = s["trades"][0]
    assert t["exits"][0]["price"] == "103" and t["net"] == "-3" and t["alt_net"] is None


def test_t11_limit_fills_at_better_open(env):
    # 買限價 100，開盤 99 → 以 Open 與限價較低者成交
    s = run(env, [(99, 99.5, 98.5, 99)],
            {0: [("place_order", {"side": "long", "order_type": "limit", "qty": "1", "limit": "100"})]})
    assert s["position"]["entry_price"] == "99"


# ------------------------------------------------------------------ T12
def test_t12_fees_and_single_losing_trade(env):
    bars = [FLAT, (110, 110, 110, 110), (90, 90, 90, 90)]
    s = run(env, bars, {0: [long_mkt(qty="2")], 1: [("close_position", {"qty": "1"})],
                        2: [("close_position", {"qty": "1"})]}, fee="10")
    t = s["trades"][0]
    fees = D(t["entry_fee"]) + sum(D(e["fee"]) for e in t["exits"])
    assert fees == D("0.40")                         # 0.20 + 0.11 + 0.09
    assert s["balance"] == "999.6"                   # 最終 999.60
    assert len(s["trades"]) == 1 and t["net"] == "-0.4"
    rep = reports.build(env.svc, {"mode": "practice"})
    sm = rep["summary"]
    assert sm["closed_trades"] == 1 and sm["wins"] == 0 and sm["win_rate"] == 0.0
    assert sm["profit_factor"] is None or sm["profit_factor"] == 0.0
    assert sm["avg_r"] is None and sm["r_samples"] == 0   # 未設初始 SL → R 不計


def test_t12_curves_not_concatenated_across_backtests(env):
    bars = [FLAT, (110, 110, 110, 110), (90, 90, 90, 90), FLAT, (95, 95, 95, 95)]
    env.load(scripted(T0, bars))
    ids = []
    for _ in range(2):
        bt = env.backtest(T0, initial="1000")
        env.op(bt["id"], *long_mkt(qty="1"))
        env.adv(bt["id"], minutes=1)
        env.op(bt["id"], "close_position", {})
        env.adv(bt["id"], minutes=1)      # 於 110 平倉，+10
        ids.append(bt["id"])
    rep = reports.build(env.svc, {"mode": "practice"})
    assert len(rep["backtests"]) == 2
    for b in rep["backtests"]:
        assert [p["balance"] for p in b["curve"]] == ["1000", "1010"]   # 各自從起始資金開始
    assert rep["summary"]["net_pnl"] == "20" and rep["summary"]["profit_factor"] is None  # 無虧損 → N/A


def test_t12_drawdown_from_initial_peak(env):
    bars = [FLAT, (90, 90, 90, 90), (90, 90, 90, 90), (99, 99, 99, 99)]
    s = run(env, bars, {0: [long_mkt(qty="1")], 1: [("close_position", {})], 2: [long_mkt(qty="1")],
                        3: [("close_position", {})]})
    assert s["balance"] == "999"
    rep = reports.build(env.svc, {"mode": "practice"})
    assert rep["backtests"][0]["max_drawdown"] == pytest.approx(0.01)   # 1000 → 990
    assert rep["summary"]["profit_factor"] == pytest.approx(0.9)


def test_initial_capital_must_be_positive(env):
    env.load(scripted(T0, [FLAT]))
    with pytest.raises(ApiError):
        env.backtest(T0, initial="0")


# ---------------------------------------------------------------- 槓桿
def test_leverage_margin_check_and_pnl(env):
    T = ms("2024-03-05 12:00")
    env.load(scripted(T, [FLAT, (101, 101, 101, 101), (101, 101, 101, 101)]))
    bid = env.backtest(T, initial="1000", fee="10", leverage="100")["id"]
    env.pause(bid, market_fill=False, partial_close=False)
    assert env.svc.snapshot(bid)["leverage"] == 100
    # 名目 50,000（500 BTC × 100）：保證金 500 + 費用 50 ≤ 1000 → 可下
    env.op(bid, "place_order", {"side": "long", "order_type": "market", "qty": "500"})
    s = env.adv(bid, minutes=1)
    assert s["position"]["qty"] == "500" and s["balance"] == "950"       # 只扣進場費，保證金不另外扣帳
    env.op(bid, "close_position", {})
    s = env.adv(bid, minutes=1)
    assert s["position"] is None and s["balance"] == "1399.5"           # +500 損益 −50.5 出場費
    # 超過保證金上限 → 拒絕
    with pytest.raises(Exception) as e:
        env.op(bid, "place_order", {"side": "long", "order_type": "market", "qty": "2000"})
    assert "槓桿" in str(e.value)


def test_leverage_default_is_one_and_validated(env):
    T = ms("2024-03-05 12:00")
    env.load(scripted(T, [FLAT, FLAT]))
    bid = env.backtest(T, initial="1000")["id"]
    assert env.svc.snapshot(bid)["leverage"] == 1
    with pytest.raises(Exception):
        env.op(bid, "place_order", {"side": "long", "order_type": "market", "qty": "11"})
    for bad in ("0", "101", "2.5", "abc"):
        with pytest.raises(Exception):
            env.backtest(T, leverage=bad)


def test_leverage_survives_rewind(env):
    T = ms("2024-03-05 12:00")
    env.load(scripted(T, [FLAT] * 6))
    bid = env.backtest(T, initial="1000", leverage="50")["id"]
    env.pause(bid, market_fill=False)
    env.op(bid, "place_order", {"side": "long", "order_type": "market", "qty": "300"})
    s = env.adv(bid, minutes=3)
    assert s["position"]["qty"] == "300"
    r = env.svc.rewind(bid, {"state_version": s["state_version"], "to": T + 2 * MIN, "confirm": True})
    assert r["leverage"] == 50 and r["position"]["qty"] == "300"        # 重建時沿用槓桿，不因保證金檢查而丟單


# ---------------------------------------------------------------- 全倉強平
def _lev(env, bars, side="long", sl=None, tp=None, qty="500", otype="market", limit=None, initial="1000"):
    T = ms("2024-03-05 12:00")
    env.load(scripted(T, bars))
    bid = env.backtest(T, initial=initial, leverage="100")["id"]
    env.pause(bid, market_fill=False, limit_fill=False, sl=False, tp=False)
    env.op(bid, "place_order", {"side": side, "order_type": otype, "qty": qty, "sl": sl, "tp": tp, "limit": limit})
    return bid


def test_liq_price_cross_long_and_short(env):
    bid = _lev(env, [FLAT, FLAT])
    s = env.adv(bid, minutes=1)
    assert s["liquidation"] and s["liq_price"] == "98.4"          # (50000−1000) ÷ (500×0.996) = 98.39
    env2_T = ms("2024-03-06 12:00")
    env.load(scripted(env2_T, [FLAT, FLAT]))
    b2 = env.backtest(env2_T, initial="1000", leverage="100")["id"]
    env.op(b2, "place_order", {"side": "short", "order_type": "market", "qty": "500"})
    env.pause(b2, market_fill=False)
    assert env.adv(b2, minutes=1)["liq_price"] == "101.6"         # (1000+50000) ÷ (500×1.004) = 101.59


def test_liq_long_intrabar_wipes_balance_and_always_pauses(env):
    bid = _lev(env, [FLAT, (100, 100, 98, 99), FLAT, FLAT])
    s = env.adv(bid, minutes=4)
    assert s["advanced"] == 2 and s["stop"]["reason"] == "event"  # 強平一律暫停
    t = s["trades"][0]
    assert s["position"] is None and s["balance"] == "0"
    assert t["exit_reason"] == "liquidation" and t["net"] == "-1000"
    assert D(t["exits"][0]["price"]).quantize(D("0.01")) == D("98.39")
    with pytest.raises(Exception):                                # 餘額歸零後不得再開倉
        env.op(bid, "place_order", {"side": "long", "order_type": "market", "qty": "0.001"})


def test_liq_sl_closer_than_liq_exits_by_sl(env):
    bid = _lev(env, [FLAT, (100, 100, 98, 99), FLAT], sl="99")
    s = env.adv(bid, minutes=3)
    assert s["trades"][0]["exit_reason"] == "sl" and s["balance"] == "500"


def test_liq_gap_open_through_liq_even_with_sl(env):
    bid = _lev(env, [FLAT, (97, 97, 96, 96), FLAT], sl="99")
    s = env.adv(bid, minutes=3)
    t = s["trades"][0]
    assert t["exit_reason"] == "liquidation" and t["exits"][0]["at_open"] and t["exits"][0]["price"] == "97"
    assert s["balance"] == "0" and t["net"] == "-1000"            # 穿倉不產生負餘額


def test_liq_short_mirror_and_tp_same_bar_is_liquidation(env):
    bid = _lev(env, [FLAT, (100, 102, 95, 100), FLAT], side="short", tp="96")
    s = env.adv(bid, minutes=3)
    t = s["trades"][0]
    assert t["exit_reason"] == "liquidation" and t["uncertain"] and s["balance"] == "0"


def test_liq_intrabar_limit_entry_then_liq_same_bar(env):
    bid = _lev(env, [(102, 102, 102, 102), (102, 102, 98, 99), FLAT], otype="limit", limit="100")
    s = env.adv(bid, minutes=3)
    assert s["trades"][0]["exit_reason"] == "liquidation" and s["balance"] == "0"


def test_liq_not_triggered_at_1x_long_and_rewind_keeps_rule(env):
    T = ms("2024-03-05 12:00")
    env.load(scripted(T, [FLAT, (100, 100, 5, 5), (5, 5, 5, 5), (5, 5, 5, 5)]))
    bid = env.backtest(T, initial="1000")["id"]
    env.pause(bid, market_fill=False)
    env.op(bid, "place_order", {"side": "long", "order_type": "market", "qty": "10"})
    s = env.adv(bid, minutes=3)
    assert s["position"] is not None and s["liq_price"] is None   # 1 倍多單不會被強平
    r = env.svc.rewind(bid, {"state_version": s["state_version"], "to": T + MIN, "confirm": True})
    assert r["liquidation"] is True


def test_liq_disabled_for_backtests_created_before_feature(env):
    from brl import engine
    st = engine.new_state("1000", leverage="100", liquidation=False)
    engine.place_order(st, 0, D("100"), side="long", type="market", qty="500")
    engine.step(st, 0, D(100), D(100), D(100), D(100))
    engine.step(st, MIN, D(100), D(100), D(90), D(90))
    assert st["position"] is not None and engine.liq_price(st) is None
