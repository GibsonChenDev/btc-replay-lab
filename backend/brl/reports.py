"""績效報表（規格 §5.6、§5.7、§5.1 帳務）。不含資金費率與強平模擬。"""
from __future__ import annotations

import json
from decimal import Decimal

from .engine import D, S

ZERO = Decimal(0)


def _metrics(trades: list[dict]) -> dict:
    n = len(trades)
    nets = [D(t["net"]) for t in trades]
    wins = sum(1 for x in nets if x > 0)
    pos = sum((x for x in nets if x > 0), ZERO)
    neg = -sum((x for x in nets if x < 0), ZERO)
    rs = [D(t["r"]) for t in trades if t.get("r") is not None]
    uncertain = [t for t in trades if t.get("uncertain")]
    unest = [t for t in uncertain if t.get("alt_net") is None]
    optimistic = sum((D(t["alt_net"]) if t.get("alt_net") is not None else D(t["net"]) for t in trades), ZERO)
    return {
        "closed_trades": n,
        "wins": wins,
        "win_rate": float(wins / Decimal(n)) if n else None,  # 淨利為正 ÷ 已平筆數（兩平計入分母）
        "net_pnl": S(sum(nets, ZERO)),
        "avg_r": float(sum(rs, ZERO) / len(rs)) if rs else None,
        "r_samples": len(rs),
        "profit_factor": float(pos / neg) if neg > 0 else None,  # 無虧損時不顯示虛構比值
        "gross_profit": S(pos), "gross_loss": S(neg),
        "fees": S(sum((D(t["entry_fee"]) + sum((D(e["fee"]) for e in t["exits"]), ZERO) for t in trades), ZERO)),
        "uncertain_trades": len(uncertain),
        "unestimated_trades": len(unest),
        "conservative_net": S(sum(nets, ZERO)),
        "optimistic_net": S(optimistic),
    }


def _curve(initial: Decimal, trades: list[dict]) -> tuple[list[dict], float]:
    """單一回測的已實現資金曲線與最大回撤（自含初始資金的歷史高點計算）。"""
    bal = peak = initial
    dd = ZERO
    pts = [{"T": None, "balance": S(bal)}]
    for t in sorted(trades, key=lambda x: (x["closed_T"], x["id"])):
        bal += D(t["net"])
        peak = max(peak, bal)
        if peak > 0:
            dd = max(dd, (peak - bal) / peak)
        pts.append({"T": t["closed_T"], "balance": S(bal), "trade_id": t["id"]})
    return pts, float(dd)


def build(svc, f: dict) -> dict:
    mode = f.get("mode") or "formal"
    c = svc.conn()
    accounts = {r["id"]: r["name"] for r in c.execute("SELECT id,name FROM accounts")}
    rows = c.execute("SELECT * FROM backtests WHERE mode=? ORDER BY created_at", (mode,)).fetchall()
    all_trades: list[dict] = []
    per_bt = []
    excluded = []
    open_positions = 0
    costs = set()
    for r in rows:
        if f.get("account_id") and r["account_id"] != f["account_id"]:
            continue
        snap = json.loads(r["strategy_snapshot"] or "{}")
        if f.get("strategy_version_id") and r["strategy_version_id"] != f["strategy_version_id"]:
            continue
        if f.get("strategy_id") and snap.get("strategy_id") != f["strategy_id"]:
            continue
        if f.get("backtest_id") and r["id"] != f["backtest_id"]:
            continue
        issues = svc.data_check(r["id"])
        if issues:
            # 行情缺漏 / 變更影響的結果不得列入正式績效
            excluded.append({"id": r["id"], "name": r["name"], "issues": len(issues)})
            continue
        st = json.loads(r["state"])
        if st["position"] is not None:
            open_positions += 1
        closed = [t for t in st["trades"] if t["closed_T"] is not None]
        if f.get("from") is not None:
            closed = [t for t in closed if t["closed_T"] >= int(f["from"])]
        if f.get("to") is not None:
            closed = [t for t in closed if t["closed_T"] < int(f["to"])]
        label = f"{snap.get('strategy_name', '')} v{snap.get('version', '')}"
        for t in closed:
            all_trades.append({**t, "backtest_id": r["id"], "backtest_name": r["name"],
                               "account_id": r["account_id"], "account_name": accounts.get(r["account_id"], ""),
                               "mode": r["mode"], "strategy_version_id": r["strategy_version_id"],
                               "strategy_id": snap.get("strategy_id"), "strategy_label": label})
        costs.add((st["fee_bps"], st["slip_bps"]))
        pts, dd = _curve(D(st["initial"]), closed)
        per_bt.append({"id": r["id"], "name": r["name"], "initial": st["initial"], "strategy_label": label,
                       "account_name": accounts.get(r["account_id"], ""), "fee_bps": st["fee_bps"],
                       "slip_bps": st["slip_bps"], "curve": pts, "max_drawdown": dd,
                       "open_position": st["position"] is not None, **_metrics(closed)})
    groups = {}
    gb = f.get("group_by")
    if gb in ("strategy_version_id", "account_id", "strategy_id"):
        names = {"strategy_version_id": "strategy_label", "account_id": "account_name", "strategy_id": "strategy_label"}
        for t in all_trades:
            g = groups.setdefault(t[gb], {"label": t[names[gb]], "trades": []})
            g["trades"].append(t)
        groups = {k: {"label": v["label"], **_metrics(v["trades"]),
                      "max_drawdown": max((b["max_drawdown"] for b in per_bt if any(
                          t["backtest_id"] == b["id"] for t in v["trades"])), default=0.0)}
                  for k, v in groups.items()}
    return {
        "mode": mode, "summary": _metrics(all_trades),
        # 跨獨立回測只比較逐次曲線與回撤，不拼接帳戶餘額
        "max_drawdown": max((b["max_drawdown"] for b in per_bt), default=None),
        "backtests": per_bt, "groups": groups,
        "trades": sorted(all_trades, key=lambda t: t["closed_T"], reverse=True)[:2000],
        "open_positions": open_positions, "excluded": excluded,
        "cost_settings": [{"fee_bps": a, "slip_bps": b} for a, b in sorted(costs)],
        "notes": [
            "模擬結果，不含資金費率與強平模擬；日內交易也可能跨過資金結算時點。",
            "樂觀對照只替換可計算的歧義出場，沒有重演後續資金或人工決策，不是真實成交。",
            "最大回撤為各回測逐次已實現餘額相對先前最高餘額的最大下降比例；不同回測不拼接資金曲線。",
        ],
    }
