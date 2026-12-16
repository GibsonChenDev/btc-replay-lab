"""T06、T07、T09、T13：錨點、RSI 穩定性、事件暫停、回退、冪等與重送。"""
import json
import threading
import uuid

import pytest

from brl import backup, reports
from brl.service import ApiError, Service
from conftest import DAY, MIN, Env, bar, ms, scripted, wave

D0 = ms("2024-03-04 00:00")


# ------------------------------------------------------------------ T06
def test_t06_rect_anchor_is_stored_raw_and_never_rewritten(env):
    env.load(wave(D0 - 5 * DAY, 7 * 1440))
    T = ms("2024-03-05 07:07")
    bid = env.backtest(T)["id"]
    d = {"id": "ob1", "type": "rect", "points": [{"t": ms("2024-03-05 03:07"), "p": 101.37}, {"t": ms("2024-03-05 06:41"), "p": 98.12}],
         "color": "#a855f7", "width": 1, "extend": True, "text": "OB"}
    env.op(bid, "draw_put", {"drawing": d})
    # 切換各週期讀圖、推進、再讀：錨點（UTC 毫秒 + 價格）一字不差
    for tf in ("1m", "15m", "4H", "1D", "1W", "7m"):
        env.svc.klines(bid, tf, None, 300, 14, True)
        assert env.svc.snapshot(bid)["drawings"]["ob1"] == d
    env.adv(bid, minutes=60)
    assert env.svc.snapshot(bid)["drawings"]["ob1"] == d


def test_t06_left_paging_does_not_change_rsi(env):
    env.load(wave(D0 - 30 * DAY, 32 * 1440, seed=7))
    bid = env.backtest(ms("2024-03-05 07:07"))["id"]
    for tf in ("1m", "5m", "15m", "1H"):
        first = env.svc.klines(bid, tf, None, 300, 14, True)["bars"]
        seen = {b[0]: b[6] for b in first}
        before = first[0][0]
        for _ in range(4):   # 向左拖曳載入四頁
            page = env.svc.klines(bid, tf, before, 300, 14, True)["bars"]
            if not page:
                break
            for b in page:
                seen.setdefault(b[0], b[6])
            before = page[0][0]
        big = env.svc.klines(bid, tf, None, 1500, 14, True)["bars"]
        again = env.svc.klines(bid, tf, None, 300, 14, True)["bars"]
        assert [b[6] for b in again] == [b[6] for b in first]
        for b in big:
            if b[0] in seen:
                assert b[6] == seen[b[0]], (tf, b[0])      # 左移前後值完全一致
        assert sum(1 for b in first if b[6] is not None) > 290


def test_t06_export_import_roundtrip_keeps_drawings_orders_strategy(make_env, tmp_path):
    a = make_env("a")
    rows = wave(D0 - 2 * DAY, 4 * 1440)
    a.load(rows)
    sv = a.svc.save_strategy({"name": "OB 回踩", "description": "4H OB → 15m CHoCH → 1m 進場",
                              "checklist": ["4H OB", "15m CHoCH"], "conditions": "RR ≥ 2", "tags": ["SMC"]})
    acc = a.svc.accounts()[0]["id"]
    bt = a.svc.create_backtest({"mode": "formal", "account_id": acc, "strategy_version_id": sv["version_id"],
                                "initial": "5000", "fee_bps": "4", "slip_bps": "1",
                                "select": {"kind": "datetime", "datetime": "2024-03-05T15:07"}})
    bid = bt["id"]
    a.op(bid, "draw_put", {"drawing": {"id": "l1", "type": "trend", "points": [{"t": D0, "p": 99.5}, {"t": D0 + 3600_000, "p": 102.25}], "color": "#2962ff", "width": 2}})
    a.op(bid, "place_order", {"side": "long", "order_type": "limit", "qty": "1.5", "limit": "80", "sl": "70", "tp": "120"})
    a.adv(bid, minutes=30)
    before = a.svc.snapshot(bid)
    z = backup.make_archive(a.paths, a.market, tmp_path / "exp.zip")
    b = make_env("b")
    b.load(rows)     # 有相同行情的新目錄
    rep = backup.inspect(b.paths, b.market, z)
    assert rep["ok"] and rep["new_backtests"] == 1 and not rep["market_issues"]
    backup.apply(b.paths, b.market, b.svc, rep["token"], rep["plan"])
    after = Service(b.paths.user_db, b.market).snapshot(bid)
    for k in ("T", "drawings", "entry_order", "strategy", "balance", "trades", "alerts", "mode", "fee_bps", "slip_bps", "state_version"):
        assert after[k] == before[k], k
    assert after["strategy"]["checklist"] == ["4H OB", "15m CHoCH"] and after["data_issues"] == []
    assert b.adv(bid, minutes=5)["T"] == before["T"] + 5 * MIN       # 行情相符 → 可續播


# ------------------------------------------------------------------ T07
def _t07_env(env):
    T = ms("2024-03-05 15:45")     # 台北 23:45，15 分鐘後跨台北午夜
    rows = [bar(T - (3 - i) * MIN, 100, 100, 100, 100) for i in range(3)]
    for i in range(40):
        l = 94 if i == 4 else 99.5       # 第 5 分鐘觸及買限價 95
        rows.append(bar(T + i * MIN, 100, 100.5, l, 100))
    env.load(rows)
    bid = env.backtest(T)["id"]
    env.op(bid, "place_order", {"side": "long", "order_type": "limit", "qty": "1", "limit": "95"})
    return bid, T


def test_t07_fast_forward_pauses_at_fill_minute(env):
    bid, T = _t07_env(env)
    r = env.adv(bid, minutes=15)
    assert r["advanced"] == 5 and r["T"] == T + 5 * MIN and r["stop"]["reason"] == "event"
    assert r["position"]["entry_price"] == "95" and r["position"]["entry_T"] == T + 4 * MIN


def test_t07_pause_off_still_processes_every_minute(env):
    bid, T = _t07_env(env)
    env.pause(bid, limit_fill=False)
    r = env.adv(bid, minutes=15)
    assert r["advanced"] == 15 and r["stop"]["reason"] == "target"
    assert r["position"]["entry_price"] == "95" and r["position"]["entry_T"] == T + 4 * MIN   # 關閉暫停仍逐分鐘成交
    assert [e["type"] for e in r["new_events"]] == ["limit_fill"]


def test_t07_pending_order_survives_midnight(env):
    T = ms("2024-03-05 15:45")
    env.load(wave(T - 10 * MIN, 10 + 600, base=100, amp=2))
    bid = env.backtest(T)["id"]
    env.op(bid, "place_order", {"side": "long", "order_type": "limit", "qty": "1", "limit": "50", "sl": "40"})
    r = env.adv(bid, minutes=30)            # 跨台北午夜
    assert r["entry_order"] is not None
    r = env.adv(bid, minutes=540)           # 跨 UTC 午夜
    assert r["T"] > ms("2024-03-06 00:00") and r["entry_order"]["limit"] == "50" and r["stop"]["reason"] == "target"


def test_t07_alert_semantics_and_event_order(env):
    T = ms("2024-03-05 10:00")
    rows = scripted(T, [(100, 100, 100, 100), (100, 103, 100, 100), (106, 107, 105, 106), (100, 100, 97, 99)])
    env.load(rows)
    bid = env.backtest(T)["id"]
    env.op(bid, "add_alert", {"price": "102"})                   # 向上：High ≥ 102
    env.op(bid, "add_alert", {"price": "105", "kind": "stop_price"})
    env.op(bid, "add_alert", {"price": "98"})                    # 向下：Low ≤ 98
    r = env.adv(bid, minutes=10)
    assert r["advanced"] == 2 and r["stop"]["events"][0]["price"] == "102"
    r = env.adv(bid, minutes=10)
    assert r["advanced"] == 1 and r["stop"]["events"][0]["type"] == "stop_price"      # 跳空亦觸發
    r = env.adv(bid, minutes=10)
    assert r["advanced"] == 1 and r["stop"]["events"][0]["price"] == "98"
    assert all(a["triggered_T"] for a in r["alerts"])            # 一次性


def test_end_of_range_pauses_and_keeps_position(env):
    T = ms("2024-03-05 10:00")
    env.load(wave(T - 5 * MIN, 5 + 3 * 1440))
    bid = env.backtest(T, days=1)["id"]
    env.op(bid, "place_order", {"side": "long", "order_type": "market", "qty": "1"})
    env.pause(bid, market_fill=False)
    r = env.adv(bid, minutes=1440)
    r = env.adv(bid, minutes=1440)
    assert r["T"] == T + DAY and r["at_end"] and r["position"] is not None     # 終點暫停，保留持倉
    assert env.adv(bid, minutes=10)["advanced"] == 0
    assert reports.build(env.svc, {"mode": "practice"})["summary"]["closed_trades"] == 0   # 未平倉不算已完成
    env.svc.extend(bid, T + 2 * DAY)                                            # 可延長有效範圍
    assert env.adv(bid, minutes=10)["advanced"] == 10


def test_gap_stops_before_gap_and_resumes_after_repair(env):
    T = ms("2024-03-05 10:00")
    rows = wave(T - 5 * MIN, 65)
    hole = T + 20 * MIN
    env.load([r for r in rows if r[0] != hole])
    bt = env.backtest(T)
    assert bt["validation"]["contiguous_until"] == hole
    bid = bt["id"]
    r = env.adv(bid, minutes=40)
    assert r["T"] == hole and r["stop"]["reason"] == "gap" and r["stop"]["gap_from"] == hole
    assert env.adv(bid, minutes=5)["advanced"] == 0              # 不跳過、不補值
    env.load([r for r in rows if r[0] == hole])                   # 手動修復
    snap = env.svc.snapshot(bid)
    assert snap["data_issues"] == []                             # 已用過的區間內容未變 → 複驗通過
    r = env.adv(bid, minutes=20)
    assert r["stop"]["reason"] == "target" and r["T"] == hole + 20 * MIN      # 修復後續播


# ------------------------------------------------------------------ T09
def _t09(env, mode):
    T = ms("2024-03-05 10:00")
    env.load(wave(T - 10 * MIN, 10 + 400, base=100, amp=3, seed=4))
    bid = env.backtest(T, mode=mode)["id"]
    env.pause(bid, limit_fill=False, sl=False, tp=False, partial_close=False)
    env.op(bid, "place_order", {"side": "long", "order_type": "market", "qty": "2"})
    env.adv(bid, minutes=10)
    env.op(bid, "draw_put", {"drawing": {"id": "d1", "type": "hline", "points": [{"t": T, "p": 100}], "color": "#fff", "width": 1}})
    mid = env.svc.snapshot(bid)
    env.adv(bid, minutes=5)
    env.op(bid, "close_position", {})
    env.op(bid, "draw_put", {"drawing": {"id": "d2", "type": "hline", "points": [{"t": T, "p": 101}], "color": "#fff", "width": 1}})
    env.adv(bid, minutes=20)
    return bid, T, mid


def test_t09_practice_rewind_restores_position_then_redo(env):
    bid, T, mid = _t09(env, "practice")
    end = env.svc.snapshot(bid)
    assert end["position"] is None and len(end["trades"]) == 1 and end["trades"][0]["closed_T"] is not None
    target = T + 12 * MIN
    pv = env.svc.rewind(bid, {"state_version": end["state_version"], "to": target})
    assert pv["preview"] and pv["discard_ops"] == 2               # 未確認前不捨棄
    assert env.svc.snapshot(bid)["T"] == end["T"]
    r = env.svc.rewind(bid, {"state_version": end["state_version"], "to": target, "confirm": True})
    assert r["T"] == target and r["position"]["qty"] == "2" and r["position"]["entry_price"] == mid["position"]["entry_price"]
    assert r["balance"] == mid["balance"] and r["trades"][0]["closed_T"] is None
    assert set(r["drawings"]) == {"d1"}                            # 繪圖一併還原
    assert r["max_T"] == end["max_T"]                              # 倒退不抹除已看歷史
    # 回退後重做：不得帶回未來狀態或重複入帳
    env.adv(bid, minutes=3)
    env.op(bid, "close_position", {"qty": "1"})
    s = env.adv(bid, minutes=30)
    assert len(s["trades"]) == 1 and s["position"]["qty"] == "1" and len(s["trades"][0]["exits"]) == 1
    # 回到起點
    r0 = env.svc.rewind(bid, {"state_version": s["state_version"], "to": T, "confirm": True})
    assert r0["T"] == T and r0["balance"] == r0["initial"] and not r0["trades"] and not r0["drawings"]


def test_t09_formal_rewind_rejected(env):
    bid, T, _ = _t09(env, "formal")
    before = env.svc.snapshot(bid)
    with pytest.raises(ApiError) as e:
        env.svc.rewind(bid, {"state_version": before["state_version"], "to": T, "confirm": True})
    assert e.value.status == 403
    with pytest.raises(ApiError):                                  # 也不能藉由「推進到較早時間」倒退
        env.svc.advance(bid, {"state_version": before["state_version"], "to": T})
    with pytest.raises(ApiError) as e2:
        env.svc.delete_backtest(bid)
    assert e2.value.status == 403
    after = env.svc.snapshot(bid)
    assert json.dumps(after, sort_keys=True) == json.dumps(before, sort_keys=True)
    env.op(bid, "set_note", {"trade_id": after["trades"][0]["id"], "note": "事後補筆記"})   # 可補筆記
    assert env.svc.snapshot(bid)["trades"][0]["notes"] == "事後補筆記"


def test_t09_repeated_dates_only_warn_once(env):
    T = ms("2024-03-05 10:00")
    env.load(wave(T - 10 * MIN, 10 + 600))
    first = env.backtest(T + 30 * MIN, mode="practice")["id"]
    env.adv(first, minutes=60)                                     # 看過 10:30–11:30
    bid = env.backtest(T, mode="formal")["id"]
    r = env.adv(bid, minutes=120)
    assert r["T"] == T + 30 * MIN and r["stop"]["reason"] == "seen"     # 進入重疊區間前提示
    assert env.adv(bid, minutes=10)["advanced"] == 0                    # 尚未確認
    env.op(bid, "ack_seen")
    r = env.adv(bid, minutes=120)
    assert r["advanced"] == 120 and r["stop"]["reason"] == "target"     # 只提示一次，可繼續
    # 練習模式不提示
    p = env.backtest(T, mode="practice")["id"]
    assert env.adv(p, minutes=120)["advanced"] == 120


def test_t09_resume_after_restart_no_double_booking(env):
    bid, T, _ = _t09(env, "formal")
    before = env.svc.snapshot(bid)
    env.svc.close(); env.market.close()
    e2 = Env(env.paths.root)                                       # 關閉重開
    after = e2.svc.snapshot(bid)
    assert json.dumps(after, sort_keys=True) == json.dumps(before, sort_keys=True)
    r = e2.adv(bid, minutes=10)
    assert len(r["trades"]) == 1 and r["balance"] == before["balance"] and r["T"] == before["T"] + 10 * MIN


def test_t09_strategy_new_version_does_not_change_old_results(env):
    T = ms("2024-03-05 10:00")
    env.load(scripted(T, [(100, 100, 100, 100), (110, 110, 110, 110), (110, 110, 110, 110)]))
    sv = env.svc.save_strategy({"name": "S1", "description": "v1 規則", "checklist": ["a"]})
    acc = env.svc.accounts()[0]["id"]
    bt = env.svc.create_backtest({"mode": "formal", "account_id": acc, "strategy_version_id": sv["version_id"],
                                  "initial": "1000", "select": {"kind": "datetime", "datetime": "2024-03-05T18:00"}})
    bid = bt["id"]
    env.op(bid, "place_order", {"side": "long", "order_type": "market", "qty": "1"})
    env.pause(bid, market_fill=False, partial_close=False)
    env.adv(bid, minutes=1)
    env.op(bid, "close_position", {})
    env.adv(bid, minutes=1)
    rep1 = reports.build(env.svc, {"mode": "formal", "strategy_version_id": sv["version_id"]})
    r = env.svc.save_strategy({"strategy_id": sv["strategy_id"], "version_id": sv["version_id"], "description": "v2 改規則", "checklist": ["b", "c"]})
    assert r["new_version"] and r["version_id"] != sv["version_id"]      # 已使用 → 另建版本
    snap = env.svc.snapshot(bid)
    assert snap["strategy"]["description"] == "v1 規則" and snap["strategy"]["checklist"] == ["a"]
    rep2 = reports.build(env.svc, {"mode": "formal", "strategy_version_id": sv["version_id"]})
    assert rep1["summary"] == rep2["summary"] and rep2["summary"]["net_pnl"] == "10"
    assert reports.build(env.svc, {"mode": "formal", "strategy_version_id": r["version_id"]})["summary"]["closed_trades"] == 0
    grp = reports.build(env.svc, {"mode": "formal", "group_by": "strategy_version_id"})["groups"]
    assert list(grp) == [sv["version_id"]] and grp[sv["version_id"]]["label"] == "S1 v1"
    # 練習與正式分開統計
    assert reports.build(env.svc, {"mode": "practice"})["summary"]["closed_trades"] == 0


# ------------------------------------------------------------------ T13
def test_t13_double_click_advance_only_advances_once(env):
    T = ms("2024-03-05 10:00")
    env.load(wave(T - 10 * MIN, 400))
    bid = env.backtest(T)["id"]
    v = env.svc.snapshot(bid)["state_version"]
    results = []

    def go():
        try:
            results.append(env.svc.advance(bid, {"state_version": v, "minutes": 5})["T"])
        except ApiError as e:
            results.append(e.status)
        finally:
            env.svc.close(); env.market.close()
    ts = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert sorted(map(str, results)) == sorted(["409"] * 5 + [str(T + 5 * MIN)])
    assert env.svc.snapshot(bid)["T"] == T + 5 * MIN
    with pytest.raises(ApiError) as e:        # 以舊版本重送
        env.svc.advance(bid, {"state_version": v, "minutes": 5})
    assert e.value.status == 409 and e.value.extra["current"]["T"] == T + 5 * MIN


def test_t13_resent_order_is_not_duplicated(env):
    T = ms("2024-03-05 10:00")
    env.load(wave(T - 10 * MIN, 400))
    bid = env.backtest(T)["id"]
    oid = uuid.uuid4().hex
    p = {"side": "long", "order_type": "market", "qty": "1"}
    v = env.svc.snapshot(bid)["state_version"]
    a = env.svc.apply_op(bid, {"type": "place_order", "payload": p, "op_id": oid, "state_version": v})
    b = env.svc.apply_op(bid, {"type": "place_order", "payload": p, "op_id": oid, "state_version": v})   # 重送
    assert b["duplicate"] and b["entry_order"]["id"] == a["entry_order"]["id"] and b["state_version"] == a["state_version"]
    r = env.adv(bid, minutes=3)
    assert len(r["trades"]) == 1
    b2 = env.svc.apply_op(bid, {"type": "place_order", "payload": p, "op_id": oid, "state_version": r["state_version"]})
    assert b2["duplicate"] and len(env.svc.snapshot(bid)["trades"]) == 1 and b2["entry_order"] is None
    n_ops = env.svc.conn().execute("SELECT COUNT(*) FROM ops WHERE backtest_id=?", (bid,)).fetchone()[0]
    assert n_ops == 1
    with pytest.raises(ApiError) as e:       # 新操作但帶舊版本 → 拒絕
        env.svc.apply_op(bid, {"type": "close_position", "payload": {}, "op_id": uuid.uuid4().hex, "state_version": v})
    assert e.value.status == 409


def test_t13_stale_chart_response_is_detectable(env):
    T = ms("2024-03-05 10:00")
    env.load(wave(T - 10 * MIN, 400))
    bid = env.backtest(T)["id"]
    old = env.svc.klines(bid, "1m", None, 50, None, True)          # 推進前發出的請求
    env.adv(bid, minutes=5)
    new = env.svc.klines(bid, "1m", None, 50, None, True)
    cur = env.svc.snapshot(bid)
    assert old["T"] != cur["T"] and old["state_version"] < cur["state_version"]   # 前端據此丟棄
    assert new["T"] == cur["T"] and max(b[0] for b in old["bars"]) < T


def test_t13_import_older_formal_progress_rejected(make_env, tmp_path):
    a = make_env("a")
    T = ms("2024-03-05 10:00")
    a.load(wave(T - 10 * MIN, 400))
    bid = a.backtest(T, mode="formal")["id"]
    a.op(bid, "place_order", {"side": "long", "order_type": "market", "qty": "1"})
    a.pause(bid, market_fill=False)
    a.adv(bid, minutes=5)
    old = backup.make_archive(a.paths, a.market, tmp_path / "old.zip")
    a.op(bid, "close_position", {})
    a.adv(bid, minutes=5)                       # 本機進度較新
    before = json.dumps(a.svc.snapshot(bid), sort_keys=True)
    rep = backup.inspect(a.paths, a.market, old)
    assert not rep["ok"] and "較舊" in "".join(rep["conflicts"])
    with pytest.raises(backup.BackupError):
        backup.apply(a.paths, a.market, a.svc, rep["token"], {})
    assert json.dumps(a.svc.snapshot(bid), sort_keys=True) == before      # 原狀不變
    # 完全相同 → 略過；較新 → 可更新
    same = backup.make_archive(a.paths, a.market, tmp_path / "same.zip")
    rep = backup.inspect(a.paths, a.market, same)
    assert rep["ok"] and rep["same_backtests"] == 1 and rep["new_backtests"] == 0
    b = make_env("b")
    b.load(wave(T - 10 * MIN, 400))
    r0 = backup.inspect(b.paths, b.market, old)
    backup.apply(b.paths, b.market, b.svc, r0["token"], r0["plan"])
    r1 = backup.inspect(b.paths, b.market, same)
    assert r1["ok"] and r1["updated_backtests"] == 1
    backup.apply(b.paths, b.market, b.svc, r1["token"], r1["plan"])
    assert json.dumps(b.svc.snapshot(bid)["trades"], sort_keys=True) == json.dumps(a.svc.snapshot(bid)["trades"], sort_keys=True)
    # 分歧：b 上自行多做一步後，再匯入 a 的較新但不同歷史
    b.op(bid, "add_alert", {"price": "150"})
    a.op(bid, "add_alert", {"price": "160"})
    div = backup.make_archive(a.paths, a.market, tmp_path / "div.zip")
    r2 = backup.inspect(b.paths, b.market, div)
    assert not r2["ok"] and "分歧" in "".join(r2["conflicts"])
