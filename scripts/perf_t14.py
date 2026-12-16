"""T14 後端效能量測：四圖首次載入、逐步推進、跳播一天、記憶體與磁碟。

用法（在 backend 目錄下）：
    python ../scripts/perf_t14.py --data-dir <資料目錄> [--out ../docs/perf-backend.json]
會在該資料目錄建立一個練習回測作量測，結束後刪除。
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from brl import config, sessions, storage  # noqa: E402
from brl.marketdb import Market  # noqa: E402
from brl.service import Service  # noqa: E402

MIN, DAY = 60_000, 86_400_000


def peak_rss_mb() -> float | None:
    try:
        import resource
        v = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(v / (1024 * 1024 if sys.platform == "darwin" else 1024), 1)
    except ImportError:
        pass
    try:  # Windows
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        k32 = ctypes.WinDLL("kernel32")
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi = ctypes.WinDLL("psapi")
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
            return round(pmc.PeakWorkingSetSize / 1024 / 1024, 1)
    except Exception:  # noqa: BLE001
        pass
    return None


def timed(fn):
    t = time.perf_counter()
    r = fn()
    return (time.perf_counter() - t) * 1000, r


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    paths = config.Paths(Path(a.data_dir))
    market = Market(paths.market_db)
    svc = Service(paths.user_db, market)
    cov = market.coverage()
    if cov["first"] is None:
        sys.exit("資料目錄沒有行情，請先下載")
    iso = lambda t: datetime.fromtimestamp(t / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M")  # noqa: E731
    span_days = (cov["last"] - cov["first"]) / DAY
    # 起點：最新完整日往前 30 天的台北 15:07，確保左側有長歷史、右側可跳播
    T = cov["latest_complete_day"] - 30 * DAY + 7 * 3600_000 + 7 * MIN
    acc = svc.accounts()[0]["id"]
    ver = svc.strategies()[0]["versions"][-1]["id"]
    local = datetime.fromtimestamp(T / 1000, sessions.TAIPEI).strftime("%Y-%m-%dT%H:%M")
    bt = svc.create_backtest({"mode": "practice", "account_id": acc, "strategy_version_id": ver, "initial": "100000",
                              "name": "T14 效能量測", "select": {"kind": "datetime", "datetime": local}})
    bid = bt["id"]
    out: dict = {
        "platform": platform.platform(), "python": sys.version.split()[0], "cpu_count": os.cpu_count(),
        "measured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "data": {"first_utc": iso(cov["first"]), "last_utc": iso(cov["last"]), "span_days": round(span_days, 1),
                 "rows_1m": cov["rows"], "gaps": len(cov["gaps"])},
        "disk": storage.usage_breakdown(paths),
    }
    try:
        tfs = ["1m", "15m", "1H", "4H"]
        # 1) 四圖首次載入（冷：全新連線與空快取）
        cold = {}
        for tf in tfs + ["1D", "1W", "1M"]:
            ms_, k = timed(lambda tf=tf: svc.klines(bid, tf, None, 300, 14, True))
            cold[tf] = {"ms": round(ms_, 1), "bars": len(k["bars"])}
        ms_sess, _ = timed(lambda: svc.session_data(bid, T - 14 * DAY, T))
        out["first_load"] = {"per_chart": cold, "four_charts_total_ms": round(sum(cold[t]["ms"] for t in tfs), 1),
                             "sessions_levels_ms": round(ms_sess, 1)}
        # 2) 逐步推進：每步 = 推進 1 分鐘 + 四圖各取尾端 + 快照
        steps, sql_ops = [], []
        conn = market.conn()
        for _ in range(300):
            v = svc.snapshot(bid, light=True)["state_version"]
            n = [0]
            conn.set_progress_handler(lambda: n.__setitem__(0, n[0] + 1) or 0, 1000)
            t0 = time.perf_counter()
            svc.advance(bid, {"state_version": v, "minutes": 1})
            for tf in tfs:
                svc.klines(bid, tf, None, 4, 14, True)
            steps.append((time.perf_counter() - t0) * 1000)
            conn.set_progress_handler(None, 0)
            sql_ops.append(n[0] * 1000)
        steps.sort()
        out["step_advance"] = {"n": len(steps), "mean_ms": round(statistics.mean(steps), 2),
                               "p95_ms": round(steps[int(len(steps) * .95)], 2), "max_ms": round(steps[-1], 2),
                               "sqlite_vm_ops_per_step_max": max(sql_ops)}
        # 每步不得掃全庫：全表掃描 N 根 1m 至少需要約 N×數個 VM 指令
        out["no_full_scan"] = {
            "rows_in_db": cov["rows"], "max_vm_ops_per_step": max(sql_ops),
            "ok": max(sql_ops) < max(200_000, cov["rows"] // 4),
            "query_plan_minutes": [r[3] for r in conn.execute(
                "EXPLAIN QUERY PLAN SELECT * FROM klines WHERE open_time>=? AND open_time<? ORDER BY open_time", (0, 1))],
        }
        # 3) 跳播一天（1440 分鐘逐分鐘撮合；含一張掛單與一個提醒，確保真的逐分鐘檢查）
        lc = float(svc.snapshot(bid)["last_close"])
        v = svc.snapshot(bid, light=True)["state_version"]
        svc.apply_op(bid, {"type": "place_order", "op_id": "perf-o1", "state_version": v,
                           "payload": {"side": "long", "order_type": "limit", "qty": "0.01", "limit": str(round(lc * 0.5))}})
        v = svc.snapshot(bid, light=True)["state_version"]
        svc.apply_op(bid, {"type": "add_alert", "op_id": "perf-a1", "state_version": v, "payload": {"price": str(round(lc * 3))}})
        jumps = []
        for _ in range(5):
            v = svc.snapshot(bid, light=True)["state_version"]
            ms_, r = timed(lambda: svc.advance(bid, {"state_version": v, "minutes": 1440}))
            assert r["advanced"] == 1440, r["stop"]
            ms2, _ = timed(lambda: [svc.klines(bid, tf, None, 1445 if tf == "1m" else 300, 14, True) for tf in tfs])
            jumps.append({"advance_ms": round(ms_, 1), "four_charts_reload_ms": round(ms2, 1)})
        out["jump_one_day"] = jumps
        # 4) 練習回退（由起點重建兩天的狀態）
        v = svc.snapshot(bid, light=True)["state_version"]
        ms_, _ = timed(lambda: svc.rewind(bid, {"state_version": v, "to": T + 2 * DAY, "confirm": True}))
        out["rewind_rebuild_2_days_ms"] = round(ms_, 1)
        out["peak_rss_mb"] = peak_rss_mb()
    finally:
        svc.delete_backtest(bid)
    txt = json.dumps(out, ensure_ascii=False, indent=1)
    print(txt)
    if a.out:
        Path(a.out).write_text(txt, encoding="utf-8")


if __name__ == "__main__":
    main()
