"""模擬撮合與帳務（規格 §5、§5.1）。純函式：只依賴傳入的狀態與「當下這一分鐘」的 1m K。

狀態是可 JSON 序列化的 dict，金額一律以十進位字串保存、Decimal 計算。
引擎從不接觸未來行情：step() 一次只吃一根剛收完的 1m。
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, getcontext

getcontext().prec = 40
MIN = 60_000
BPS = Decimal(10000)
QTY_STEP = Decimal("0.001")
ZERO = Decimal(0)


class EngineError(Exception):
    pass


def D(x) -> Decimal:
    if isinstance(x, Decimal):
        return x
    try:
        d = Decimal(str(x))
    except (InvalidOperation, ValueError) as e:
        raise EngineError(f"無效數值：{x!r}") from e
    if not d.is_finite():
        raise EngineError(f"無效數值：{x!r}")
    return d


def S(d: Decimal | None) -> str | None:
    if d is None:
        return None
    s = format(d, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"


MAX_LEVERAGE = 100
MMR = Decimal("0.004")  # 維持保證金率：Binance BTCUSDT 第一級距 0.4%（簡化為固定值）


def new_state(initial: str, fee_bps: str = "0", slip_bps: str = "0", leverage: str | int = "1",
              liquidation: bool = True) -> dict:
    ini, fee, slip = D(initial), D(fee_bps), D(slip_bps)
    lev = D(str(leverage if leverage not in (None, "") else "1"))
    if lev != lev.to_integral_value() or not 1 <= lev <= MAX_LEVERAGE:
        raise EngineError(f"槓桿必須為 1 到 {MAX_LEVERAGE} 的整數")
    if ini <= 0:
        raise EngineError("起始資金必須為正")
    if fee < 0 or slip < 0 or fee >= BPS or slip >= BPS:
        raise EngineError("費率與滑價必須為 0 以上且小於 10000 bps")
    return {
        "initial": S(ini), "balance": S(ini), "fee_bps": S(fee), "slip_bps": S(slip), "leverage": int(lev), "liquidation": bool(liquidation),
        "position": None, "entry_order": None, "reduce_orders": [],
        "trades": [], "alerts": [], "events": [], "next_id": 1,
    }


def _nid(st: dict) -> int:
    i = st["next_id"]
    st["next_id"] = i + 1
    return i


def _opt(x) -> Decimal | None:
    if x is None or x == "":
        return None
    d = D(x)
    if d <= 0:
        raise EngineError("價格必須為正")
    return d


def _check_protect(side: str, ref: Decimal, sl: Decimal | None, tp: Decimal | None) -> str | None:
    if side == "long":
        if sl is not None and not sl < ref:
            return f"多單 SL（{S(sl)}）必須低於參考價 {S(ref)}"
        if tp is not None and not tp > ref:
            return f"多單 TP（{S(tp)}）必須高於參考價 {S(ref)}"
    else:
        if sl is not None and not sl > ref:
            return f"空單 SL（{S(sl)}）必須高於參考價 {S(ref)}"
        if tp is not None and not tp < ref:
            return f"空單 TP（{S(tp)}）必須低於參考價 {S(ref)}"
    return None


def _check_funds(st: dict, price: Decimal, qty: Decimal) -> str | None:
    bal = D(st["balance"])
    if bal <= 0:
        return "餘額非正，不得再開倉"
    lev = D(st.get("leverage", 1))
    need = price * qty / lev + price * qty * D(st["fee_bps"]) / BPS
    if need > bal:
        return f"所需保證金加進場費 {S(need)}（{lev} 倍槓桿）超過可用餘額 {S(bal)}"
    return None


def _log(st: dict, events: list, T: int, typ: str, **kw) -> dict:
    ev = {"T": T, "type": typ, **kw}
    st["events"].append(ev)
    if len(st["events"]) > 2000:
        del st["events"][:500]
    events.append(ev)
    return ev


# ------------------------------------------------------------------ 人工操作
def place_order(st: dict, T: int, last_close: Decimal, *, side: str, type: str, qty,
                limit=None, sl=None, tp=None) -> dict:
    """在 T 送單，最早作用於 [T, T+1m) 的新行情。"""
    if side not in ("long", "short"):
        raise EngineError("方向必須為 long 或 short")
    if type not in ("market", "limit"):
        raise EngineError("委託類型必須為 market 或 limit")
    if st["position"] is not None:
        raise EngineError("已有持倉：首版不加碼、不對沖，只能調整保護單或減倉")
    if st["entry_order"] is not None:
        raise EngineError("空倉時最多一張待進場單，請先撤單或改單")
    q = D(qty)
    if q <= 0 or q % QTY_STEP != 0:
        raise EngineError("數量必須為正，且為 0.001 BTC 的整數倍")
    lim = _opt(limit) if type == "limit" else None
    if type == "limit" and lim is None:
        raise EngineError("限價單必須填寫價格")
    slp, tpp = _opt(sl), _opt(tp)
    ref = lim if lim is not None else last_close
    err = _check_protect(side, ref, slp, tpp) or _check_funds(st, ref, q)
    if err:
        raise EngineError(err)
    o = {"id": _nid(st), "side": side, "type": type, "qty": S(q), "limit": S(lim),
         "sl": S(slp), "tp": S(tpp), "placed_T": T}
    st["entry_order"] = o
    _log(st, [], T, "order_placed", order=dict(o))
    return o


def modify_order(st: dict, T: int, last_close: Decimal, *, qty=None, limit=None, sl="", tp="") -> dict:
    o = st["entry_order"]
    if o is None:
        raise EngineError("沒有待進場單")
    q = D(qty) if qty not in (None, "") else D(o["qty"])
    if q <= 0 or q % QTY_STEP != 0:
        raise EngineError("數量必須為正，且為 0.001 BTC 的整數倍")
    lim = D(o["limit"]) if o["limit"] is not None else None
    if o["type"] == "limit" and limit not in (None, ""):
        lim = _opt(limit)
    slp = _opt(sl) if sl != "" else _opt(o["sl"])
    tpp = _opt(tp) if tp != "" else _opt(o["tp"])
    ref = lim if lim is not None else last_close
    err = _check_protect(o["side"], ref, slp, tpp) or _check_funds(st, ref, q)
    if err:
        raise EngineError(err)
    o.update(qty=S(q), limit=S(lim), sl=S(slp), tp=S(tpp), placed_T=T)
    _log(st, [], T, "order_modified", order=dict(o))
    return o


def cancel_order(st: dict, T: int, order_id: int) -> None:
    o = st["entry_order"]
    if o is not None and o["id"] == order_id:
        st["entry_order"] = None
        _log(st, [], T, "order_cancelled", order_id=order_id)
        return
    for r in st["reduce_orders"]:
        if r["id"] == order_id:
            st["reduce_orders"].remove(r)
            _log(st, [], T, "order_cancelled", order_id=order_id)
            return
    raise EngineError("找不到該委託")


def set_protection(st: dict, T: int, last_close: Decimal, *, sl="", tp="") -> None:
    """持倉中調整 SL/TP（傳 None 取消該側）。不改初始風險。"""
    p = st["position"]
    if p is None:
        raise EngineError("目前沒有持倉")
    slp = _opt(sl) if sl != "" else _opt(p["sl"])
    tpp = _opt(tp) if tp != "" else _opt(p["tp"])
    err = _check_protect(p["side"], last_close, slp, tpp)
    if err:
        raise EngineError(err)
    p["sl"], p["tp"] = S(slp), S(tpp)
    _log(st, [], T, "protection_set", sl=p["sl"], tp=p["tp"])


def close_position(st: dict, T: int, qty=None) -> dict:
    """手動平倉：下一根開盤市價減倉。"""
    p = st["position"]
    if p is None:
        raise EngineError("目前沒有持倉")
    pending = sum((D(r["qty"]) for r in st["reduce_orders"]), ZERO)
    remain = D(p["qty"]) - pending
    q = remain if qty in (None, "") else D(qty)
    if q <= 0 or q % QTY_STEP != 0:
        raise EngineError("數量必須為正，且為 0.001 BTC 的整數倍")
    if q > remain:
        raise EngineError(f"減倉數量超過可平數量 {S(remain)}")
    r = {"id": _nid(st), "qty": S(q), "placed_T": T}
    st["reduce_orders"].append(r)
    _log(st, [], T, "reduce_placed", order=dict(r))
    return r


def add_alert(st: dict, T: int, last_close: Decimal, price, kind: str = "alert", note: str = "") -> dict:
    """價格提醒 / 指定價格暫停。一次性，自設定後下一個新分鐘開始判斷。"""
    p = D(price)
    if p <= 0:
        raise EngineError("價格必須為正")
    if kind not in ("alert", "stop_price"):
        raise EngineError("無效的提醒類型")
    a = {"id": _nid(st), "price": S(p), "dir": "up" if p > last_close else "down",
         "created_T": T, "kind": kind, "note": note[:200], "triggered_T": None}
    st["alerts"].append(a)
    return a


def remove_alert(st: dict, alert_id: int) -> None:
    n = len(st["alerts"])
    st["alerts"] = [a for a in st["alerts"] if a["id"] != alert_id]
    if len(st["alerts"]) == n:
        raise EngineError("找不到該提醒")


def set_note(st: dict, trade_id: int, note: str) -> None:
    for t in st["trades"]:
        if t["id"] == trade_id:
            t["notes"] = note[:4000]
            return
    raise EngineError("找不到該交易")


# ------------------------------------------------------------------ 撮合
def _trade(st: dict, tid: int) -> dict:
    for t in reversed(st["trades"]):
        if t["id"] == tid:
            return t
    raise EngineError("內部錯誤：找不到交易")


def _open(st: dict, events: list, m: int, o: dict, price: Decimal, at_open: bool) -> dict:
    qty = D(o["qty"])
    fee = price * qty * D(st["fee_bps"]) / BPS
    st["balance"] = S(D(st["balance"]) - fee)
    tid = _nid(st)
    sl = _opt(o["sl"])
    trade = {
        "id": tid, "side": o["side"], "order_type": o["type"], "entry_T": m, "entry_at_open": at_open,
        "entry_price": S(price), "qty": S(qty), "initial_sl": S(sl), "initial_tp": o["tp"],
        "risk": S(abs(price - sl) * qty) if sl is not None else None,
        "entry_fee": S(fee), "exits": [], "closed_T": None, "net": None, "r": None,
        "uncertain": False, "uncertain_reason": None, "alt_net": None, "unestimated": False, "notes": "",
    }
    st["trades"].append(trade)
    st["position"] = {"trade_id": tid, "side": o["side"], "qty": S(qty), "entry_price": S(price),
                      "entry_T": m, "sl": o["sl"], "tp": o["tp"]}
    st["entry_order"] = None
    _log(st, events, m + MIN, "limit_fill" if o["type"] == "limit" else "market_fill",
         minute=m, at_open=at_open, side=o["side"], price=S(price), qty=S(qty), fee=S(fee), trade_id=tid)
    return trade


def _exit(st: dict, events: list, m: int, qty: Decimal, price: Decimal, reason: str, at_open: bool,
          alt_price: Decimal | None = None) -> None:
    p = st["position"]
    t = _trade(st, p["trade_id"])
    sign = 1 if p["side"] == "long" else -1
    entry = D(p["entry_price"])
    fee_rate = D(st["fee_bps"]) / BPS
    fee = price * qty * fee_rate
    pnl = (price - entry) * qty * sign
    st["balance"] = S(D(st["balance"]) + pnl - fee)
    t["exits"].append({"minute": m, "at_open": at_open, "price": S(price), "qty": S(qty),
                       "reason": reason, "fee": S(fee), "pnl": S(pnl)})
    remain = D(p["qty"]) - qty
    typ = {"sl": "sl", "tp": "tp", "liquidation": "liquidation"}.get(reason, "partial_close")
    _log(st, events, m + MIN, typ, minute=m, at_open=at_open, reason=reason, price=S(price), qty=S(qty),
         fee=S(fee), pnl=S(pnl), trade_id=t["id"], remaining=S(remain))
    if remain > 0:
        p["qty"] = S(remain)
        return
    # 全平：結算整筆交易，取消所有減倉與保護單
    net = sum((D(e["pnl"]) - D(e["fee"]) for e in t["exits"]), ZERO) - D(t["entry_fee"])
    t["closed_T"] = m
    t["net"] = S(net)
    t["exit_reason"] = reason
    if t["risk"] is not None and D(t["risk"]) > 0:
        t["r"] = S((net / D(t["risk"])).quantize(Decimal("0.0001")))
    if alt_price is not None:
        alt_pnl = (alt_price - entry) * qty * sign
        alt_fee = alt_price * qty * fee_rate
        t["alt_net"] = S(net - (pnl - fee) + (alt_pnl - alt_fee))
    if st["reduce_orders"]:
        for r in st["reduce_orders"]:
            _log(st, events, m + MIN, "order_cancelled", order_id=r["id"], why="倉位已全平")
        st["reduce_orders"] = []
    st["position"] = None


def liq_price(st: dict) -> Decimal | None:
    """全倉強平價：權益（餘額 + 未實現損益）降到維持保證金（名目 × MMR）時的價格。無則 None。"""
    p = st["position"]
    if p is None or not st.get("liquidation"):
        return None
    bal, qty, entry = D(st["balance"]), D(p["qty"]), D(p["entry_price"])
    if p["side"] == "long":
        px = (entry * qty - bal) / (qty * (1 - MMR))
        return px if px > 0 else None
    return (bal + entry * qty) / (qty * (1 + MMR))


def _liq_hit(st: dict, lo: Decimal, hi: Decimal) -> Decimal | None:
    lp = liq_price(st)
    if lp is None:
        return None
    return lp if (lo <= lp if st["position"]["side"] == "long" else hi >= lp) else None


def _liquidate(st: dict, events: list, m: int, price: Decimal, at_open: bool) -> None:
    """全倉強平：以強平價（跳空則以開盤價）平倉，帳戶剩餘權益全數沒收，餘額歸零（不為負）。"""
    p = st["position"]
    t = _trade(st, p["trade_id"])
    _exit(st, events, m, D(p["qty"]), price.quantize(Decimal("0.01")), "liquidation", at_open)
    left = D(st["balance"])          # 正：被沒收的維持保證金；負：穿倉部分由交易所吸收
    st["balance"] = "0"
    ex = t["exits"][-1]
    ex["fee"] = S(D(ex["fee"]) + left)
    t["net"] = S(D(t["net"]) - left)
    if t["risk"] is not None and D(t["risk"]) > 0:
        t["r"] = S((D(t["net"]) / D(t["risk"])).quantize(Decimal("0.0001")))
    for e in reversed(events):
        if e["type"] == "liquidation":
            e["fee"], e["balance_after"], e["pnl"] = ex["fee"], "0", t["net"]  # 事件顯示整筆淨損益
            break
    if st["entry_order"] is not None:
        st["entry_order"] = None


def _mark_uncertain(st: dict, reason: str, unestimated: bool = False) -> None:
    t = _trade(st, st["position"]["trade_id"])
    t["uncertain"] = True
    t["uncertain_reason"] = reason
    if unestimated:
        t["unestimated"] = True


def _intrabar_protect(st: dict, events: list, m: int, h: Decimal, l: Decimal, slip: Decimal) -> None:
    """分鐘開始（或開盤）即持倉的部位：檢查分鐘內 SL/TP。兩者皆觸及 → 主帳 SL、TP 對照。"""
    p = st["position"]
    if p is None:
        return
    sl, tp = _opt(p["sl"]), _opt(p["tp"])
    qty = D(p["qty"])
    if p["side"] == "long":
        hit_sl = sl is not None and l <= sl
        hit_tp = tp is not None and h >= tp
        sl_px = sl * (1 - slip) if sl is not None else None
    else:
        hit_sl = sl is not None and h >= sl
        hit_tp = tp is not None and l <= tp
        sl_px = sl * (1 + slip) if sl is not None else None
    lp = _liq_hit(st, l, h)
    # SL 比強平價更靠近進場價且已觸及 → 價格必先經過 SL；否則強平優先（保守）
    if lp is not None and not (hit_sl and (sl > lp if p["side"] == "long" else sl < lp)):
        if hit_tp:
            _mark_uncertain(st, "同一分鐘 TP 與強平價皆觸及，順序不明：主帳採強平", unestimated=True)
        return _liquidate(st, events, m, lp, False)
    if hit_sl and hit_tp:
        _mark_uncertain(st, "同一分鐘 TP 與 SL 皆觸及，順序不明：主帳採 SL，另記 TP 對照")
        _exit(st, events, m, qty, sl_px, "sl", False, alt_price=tp)
    elif hit_sl:
        _exit(st, events, m, qty, sl_px, "sl", False)
    elif hit_tp:
        _exit(st, events, m, qty, tp, "tp", False)


def step(st: dict, m: int, o: Decimal, h: Decimal, l: Decimal, c: Decimal) -> list[dict]:
    """處理 [m, m+1m) 這根剛收完的 1m。只有 placed_T ≤ m 的委託生效。"""
    events: list[dict] = []
    slip = D(st["slip_bps"]) / BPS
    p = st["position"]
    if p is not None:
        # 1. 開盤已可確定的事件：開盤穿越 SL / TP
        sl, tp = _opt(p["sl"]), _opt(p["tp"])
        qty = D(p["qty"])
        long = p["side"] == "long"
        if _liq_hit(st, o, o) is not None:
            _liquidate(st, events, m, o, True)       # 開盤已越過強平價：以開盤價強平
        elif sl is not None and (o <= sl if long else o >= sl):
            _exit(st, events, m, qty, o * (1 - slip) if long else o * (1 + slip), "sl", True)
        elif tp is not None and (o >= tp if long else o <= tp):
            _exit(st, events, m, qty, o, "tp", True)
        # 2. 手動市價減倉（下一開盤）
        if st["position"] is not None:
            for r in [r for r in st["reduce_orders"] if r["placed_T"] <= m]:
                if st["position"] is None:
                    break
                st["reduce_orders"].remove(r)
                q = min(D(r["qty"]), D(st["position"]["qty"]))
                px = o * (1 - slip) if long else o * (1 + slip)
                _exit(st, events, m, q, px, "manual", True)
        # 3. 剩餘倉位檢查分鐘內 SL / TP
        _intrabar_protect(st, events, m, h, l, slip)
    else:
        eo = st["entry_order"]
        if eo is not None and eo["placed_T"] <= m:
            _try_entry(st, events, m, eo, o, h, l, c, slip)
    # 提醒：自設定後下一個新分鐘開始，跳空亦觸發
    for a in st["alerts"]:
        if a["triggered_T"] is None and a["created_T"] <= m:
            price = D(a["price"])
            if (a["dir"] == "up" and h >= price) or (a["dir"] == "down" and l <= price):
                a["triggered_T"] = m + MIN
                _log(st, events, m + MIN, a["kind"], minute=m, alert_id=a["id"], price=a["price"],
                     dir=a["dir"], note=a.get("note", ""))
    return events


def _reject(st: dict, events: list, m: int, eo: dict, why: str) -> None:
    st["entry_order"] = None
    _log(st, events, m + MIN, "order_rejected", minute=m, order=dict(eo), reason=why)


def _try_entry(st: dict, events: list, m: int, eo: dict, o: Decimal, h: Decimal, l: Decimal,
               c: Decimal, slip: Decimal) -> None:
    long = eo["side"] == "long"
    qty = D(eo["qty"])
    sl, tp = _opt(eo["sl"]), _opt(eo["tp"])
    if eo["type"] == "market":
        price, at_open = (o * (1 + slip) if long else o * (1 - slip)), True
    else:
        lim = D(eo["limit"])
        if long:
            if o <= lim:
                price, at_open = o, True  # Open 與限價較低者
            elif l <= lim:
                price, at_open = lim, False
            else:
                return
        else:
            if o >= lim:
                price, at_open = o, True
            elif h >= lim:
                price, at_open = lim, False
            else:
                return
    # 成交前以預計成交價複驗；失效則整筆拒絕，不事後移動價位
    err = _check_protect(eo["side"], price, sl, tp)
    if err:
        return _reject(st, events, m, eo, "跳空使附帶 SL/TP 失效：" + err)
    err = _check_funds(st, price, qty)
    if err:
        return _reject(st, events, m, eo, err)
    _open(st, events, m, eo, price, at_open)
    if at_open:
        # 開盤成交的新倉：本分鐘餘下區間等同既有持倉
        return _intrabar_protect(st, events, m, h, l, slip)
    # 盤中限價進場（§5.1）：無法證明先後時採可行的保守結果
    if long:
        hit_sl = sl is not None and l <= sl
        hit_tp = tp is not None and h >= tp
        sure_tp = tp is not None and c >= tp
        sl_px = sl * (1 - slip) if sl is not None else None
    else:
        hit_sl = sl is not None and h >= sl
        hit_tp = tp is not None and l <= tp
        sure_tp = tp is not None and c <= tp
        sl_px = sl * (1 + slip) if sl is not None else None
    lp = _liq_hit(st, l, h)   # 進場後才可能到達的極值：強平必在進場之後
    if lp is not None and not (hit_sl and (sl > lp if long else sl < lp)):
        return _liquidate(st, events, m, lp, False)
    if hit_sl:
        if hit_tp:
            _mark_uncertain(st, "盤中限價進場，同分鐘 SL 與 TP 皆觸及，順序不明：主帳採 SL，另記 TP 對照")
            _exit(st, events, m, qty, sl_px, "sl", False, alt_price=tp)
        else:
            _exit(st, events, m, qty, sl_px, "sl", False)
    elif sure_tp:
        _exit(st, events, m, qty, tp, "tp", False)
    elif hit_tp:
        _mark_uncertain(
            st, "盤中限價進場，同分鐘曾觸及 TP 但收盤未達，無法證明發生在進場之後：主帳留倉，對照未估",
            unestimated=True)
        _log(st, events, m + MIN, "uncertain", minute=m, trade_id=st["position"]["trade_id"],
             reason="TP 觸及先後不明，留倉")


def unrealized(st: dict, last_close: Decimal) -> Decimal:
    p = st["position"]
    if p is None:
        return ZERO
    sign = 1 if p["side"] == "long" else -1
    return (last_close - D(p["entry_price"])) * D(p["qty"]) * sign
