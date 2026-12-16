"""T05：時段、夏令時間、週末、首次觸及與嚴格突破；另含選日與關鍵價位。"""
from datetime import date

from brl import sessions as S
from conftest import DAY, MIN, bar, ms, wave

NY = next(s for s in S.DEFAULT_SESSIONS if s["id"] == "newyork")
LDN = next(s for s in S.DEFAULT_SESSIONS if s["id"] == "london")
ASIA = next(s for s in S.DEFAULT_SESSIONS if s["id"] == "asia")
KZ_ASIA = next(s for s in S.DEFAULT_SESSIONS if s["id"] == "kz_asia")
NYSE = next(s for s in S.DEFAULT_SESSIONS if s["id"] == "nyse_open")


def test_t05_uk_us_dst_switch_on_different_weeks():
    # 2024：美國 3/10 進入夏令，英國 3/31 才進入
    assert S.instance(NY, date(2024, 3, 8)) == (ms("2024-03-08 13:00"), ms("2024-03-08 22:00"))    # EST
    assert S.instance(NY, date(2024, 3, 11)) == (ms("2024-03-11 12:00"), ms("2024-03-11 21:00"))   # EDT
    assert S.instance(LDN, date(2024, 3, 11)) == (ms("2024-03-11 08:00"), ms("2024-03-11 17:00"))  # GMT
    assert S.instance(LDN, date(2024, 4, 1)) == (ms("2024-04-01 07:00"), ms("2024-04-01 16:00"))   # BST
    assert S.instance(NYSE, date(2024, 3, 11))[0] == ms("2024-03-11 13:30")
    assert S.instance(NYSE, date(2024, 3, 8))[0] == ms("2024-03-08 14:30")
    # 秋季：英國 10/27 結束、美國 11/3 結束
    assert S.instance(LDN, date(2024, 10, 28))[0] == ms("2024-10-28 08:00")
    assert S.instance(NY, date(2024, 10, 28))[0] == ms("2024-10-28 12:00")
    assert S.instance(NY, date(2024, 11, 4))[0] == ms("2024-11-04 13:00")
    assert S.instance(ASIA, date(2024, 3, 11)) == (ms("2024-03-10 23:00"), ms("2024-03-11 08:00"))  # 東京無夏令


def test_t05_friday_ny_crosses_into_taipei_saturday_and_weekend_excluded():
    fri = date(2024, 3, 15)
    st, en = S.instance(NY, fri)
    assert S.taipei_date(st).isoformat() == "2024-03-15" and S.taipei_date(en - MIN).isoformat() == "2024-03-16"
    assert S.instance(NY, date(2024, 3, 16)) is None and S.instance(NY, date(2024, 3, 17)) is None  # 依當地開始日排除週末
    # 週五 20:00 紐約的 Kill Zone 跨到週六當地 00:00，完整保留
    kst, ken = S.instance(KZ_ASIA, fri)
    assert ken - kst == 4 * 3600_000 and S.instance(KZ_ASIA, date(2024, 3, 16)) is None
    # 「當日結束」：恰在當地零點結束則不延伸；否則為結束時刻當地日期的下一個零點
    assert S.local_day_end(KZ_ASIA, ken) == ken
    assert S.local_day_end(NY, en) == ms("2024-03-16 04:00")
    assert S.next_instance_start(NY, st) == ms("2024-03-18 12:00")     # 下次同時段：跳過週末


def test_t05_weekend_btc_replay_is_continuous(env):
    fri = ms("2024-03-15 20:00")
    env.load(wave(fri - 60 * MIN, 60 + 3 * 1440))
    bid = env.backtest(fri)["id"]
    r = env.adv(bid, minutes=1440)
    r = env.adv(bid, minutes=1440)
    assert r["T"] == fri + 2 * DAY and r["stop"]["reason"] == "target"     # 週六、週日連續回放
    # 週末仍下單成交、跨日不撤單
    env.op(bid, "place_order", {"side": "long", "order_type": "market", "qty": "1"})
    assert env.adv(bid, minutes=1)["position"] is not None


def _session_env(env):
    """紐約時段 2024-03-11 12:00–21:00 UTC：高 110、低 90。之後 13 分觸及 110（相等）、27 分突破。"""
    st, en = S.instance(NY, date(2024, 3, 11))
    rows = []
    t = st - 120 * MIN
    while t < en + 600 * MIN:
        o = h = l = c = 100.0
        if t == st + 30 * MIN:
            h = 110.0
        if t == st + 200 * MIN:
            l = 90.0
        if t == en + 13 * MIN:
            h = 110.0          # 觸及（相等）
        if t == en + 27 * MIN:
            h = 110.5          # 嚴格突破
        if t == en + 40 * MIN:
            l = 90.0           # 低點觸及
        if t == en + 55 * MIN:
            l = 89.5           # 低點突破
        rows.append(bar(t, o, h, l, c))
        t += MIN
    env.load(rows)
    return st, en


def test_t05_first_touch_vs_strict_break(env):
    st, en = _session_env(env)
    T = en + 300 * MIN
    disp = dict(S.DEFAULT_SESSION_DISPLAY)
    v = S.session_view(env.market, NY, {**disp, "extend_mode": "first_touch"}, st - DAY, T, T)[-1]
    assert (v["high"], v["low"], v["open"], v["closed"]) == (110.0, 90.0, 100.0, True)
    assert v["ext_high_end"] == en + 13 * MIN and v["ext_low_end"] == en + 40 * MIN      # 觸及含相等
    v = S.session_view(env.market, NY, {**disp, "extend_mode": "first_break"}, st - DAY, T, T)[-1]
    assert v["ext_high_end"] == en + 27 * MIN and v["ext_low_end"] == en + 55 * MIN      # 突破須嚴格越過
    # 尚未發生的觸及不得被看見：T 在觸及之前 → 延伸到 T 且標示未結束
    T2 = en + 10 * MIN
    v = S.session_view(env.market, NY, {**disp, "extend_mode": "first_touch"}, st - DAY, T2, T2)[-1]
    assert v["ext_high_end"] == T2 and v["ext_high_open"] is True
    v = S.session_view(env.market, NY, {**disp, "extend_mode": "day_end"}, st - DAY, T, T)[-1]
    assert v["ext_high_end"] == min(T, S.local_day_end(NY, en))


def test_t05_session_in_progress_uses_only_known_high_low(env):
    st, en = _session_env(env)
    T = st + 20 * MIN            # 高點 110 出現在 st+30 分，此時尚未發生
    v = S.session_view(env.market, NY, S.DEFAULT_SESSION_DISPLAY, st - DAY, T + DAY, T)[-1]
    assert v["high"] == 100.0 and v["closed"] is False and "ext_high_end" not in v
    T = st + 31 * MIN
    v = S.session_view(env.market, NY, S.DEFAULT_SESSION_DISPLAY, st - DAY, T + DAY, T)[-1]
    assert v["high"] == 110.0 and v["low"] == 100.0
    assert S.session_view(env.market, NY, S.DEFAULT_SESSION_DISPLAY, st - DAY, st, st) == []   # 尚未開始不顯示


def test_levels_use_only_closed_complete_periods(env):
    d0 = ms("2024-03-04 00:00")     # 週一
    rows = wave(d0 - 7 * DAY, 9 * 1440, seed=2)
    env.load(rows)
    T = d0 + DAY + 1
    T = d0 + DAY                       # 週二 00:00 整：當日開盤價尚未可見
    lv = S.levels(env.market, d0, T + DAY, T)
    cur = [x for x in lv["days"] if x["start"] == d0 + DAY]
    assert cur == []                   # 當日尚未開始任何已收分鐘（start < T 不成立）
    T += MIN
    lv = S.levels(env.market, d0, T + DAY, T)
    cur = [x for x in lv["days"] if x["start"] == d0 + DAY][0]
    mon = [r for r in rows if d0 <= r[0] < d0 + DAY]
    assert cur["prev_high"] == max(r[2] for r in mon) / 1e6 and cur["prev_low"] == min(r[3] for r in mon) / 1e6
    assert cur["open"] == [r for r in rows if r[0] == d0 + DAY][0][1] / 1e6
    wk = [x for x in lv["weeks"] if x["start"] == d0][0]
    prev_w = [r for r in rows if d0 - 7 * DAY <= r[0] < d0]
    assert wk["prev_high"] == max(r[2] for r in prev_w) / 1e6 and wk["prev_complete"]


def test_levels_incomplete_previous_day_not_shown(env):
    d0 = ms("2024-03-04 00:00")
    rows = [r for r in wave(d0, 2 * 1440) if r[0] != d0 + 100 * MIN]   # 前一日缺一分鐘
    env.load(rows)
    T = d0 + DAY + 30 * MIN
    cur = [x for x in S.levels(env.market, d0, T, T)["days"] if x["start"] == d0 + DAY][0]
    assert cur["prev_high"] is None and cur["prev_complete"] is False


def test_day_selection_fixed_time_and_session_relative(env):
    d0 = ms("2024-03-04 00:00")
    env.load(wave(d0 - DAY, 16 * 1440))
    svc = env.svc
    for seed in range(1, 12):
        T, info = svc.pick_start({"kind": "random", "from": "2024-03-06", "to": "2024-03-17", "time": "09:30",
                                  "include_weekends": False, "seed": seed})
        td = S.taipei_date(T)
        assert td.weekday() < 5 and date(2024, 3, 6) <= td <= date(2024, 3, 17)       # 固定時間按台灣日期篩選
        assert (T + 8 * 3600_000) % DAY == (9 * 60 + 30) * MIN and info["picked_date"] == td.isoformat()
    seen = set()
    for seed in range(1, 30):
        T, _ = svc.pick_start({"kind": "random", "from": "2024-03-06", "to": "2024-03-17", "session_id": "newyork",
                               "before_min": 30, "include_weekends": True, "seed": seed})
        open_ms = T + 30 * MIN
        from zoneinfo import ZoneInfo
        from datetime import datetime
        loc = datetime.fromtimestamp(open_ms / 1000, ZoneInfo("America/New_York"))
        assert (loc.hour, loc.minute) == (8, 0) and loc.weekday() < 5                  # 依當地歷史時區換算
        seen.add(open_ms % DAY)
    assert seen == {12 * 3600_000, 13 * 3600_000}       # 3/10 前為 EST、之後為 EDT
    T, _ = svc.pick_start({"kind": "random", "from": "2024-03-07", "to": "2024-03-08", "session_id": "newyork", "before_min": 0, "seed": 1})
    assert T % DAY == 13 * 3600_000      # 3/10 之前為 EST


def test_session_boundaries_for_pause(env):
    st, en = S.instance(NY, date(2024, 3, 11))
    b = S.session_boundaries([{**NY, "enabled": True}], st - 60 * MIN, en + 60 * MIN)
    assert b[st] == ["New York 開始"] and b[en] == ["New York 結束"]
