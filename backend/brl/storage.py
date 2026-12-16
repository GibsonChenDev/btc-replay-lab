"""資料目錄容量控管（規格 §2：硬上限 10,000,000,000 bytes）。"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from . import config


class CapacityError(Exception):
    pass


def dir_usage(root: Path) -> int:
    total = 0
    for dp, _dn, fns in os.walk(root):
        for fn in fns:
            try:
                total += os.path.getsize(os.path.join(dp, fn))
            except OSError:
                pass
    return total


def usage_breakdown(paths: config.Paths) -> dict:
    out = {}
    for name in ("tmp", "backups", "screenshots", "logs", "exports"):
        out[name] = dir_usage(getattr(paths, name))
    out["market"] = sum(
        p.stat().st_size for p in paths.root.glob("market.db*") if p.is_file()
    )
    out["user"] = sum(p.stat().st_size for p in paths.root.glob("user.db*") if p.is_file())
    total = dir_usage(paths.root)
    out["total"] = total
    out["limit"] = config.hard_limit()
    out["free_in_limit"] = max(0, config.hard_limit() - total)
    try:
        out["disk_free"] = shutil.disk_usage(paths.root).free
    except OSError:
        out["disk_free"] = None
    return out


def clear_rebuildable(paths: config.Paths) -> int:
    """清除可重建的暫存（下載暫存、匯出暫存）。絕不碰交易、繪圖、備份。"""
    freed = 0
    for d in (paths.tmp, paths.exports):
        for p in d.glob("*"):
            try:
                if p.is_file():
                    freed += p.stat().st_size
                    p.unlink()
                else:
                    freed += dir_usage(p)
                    shutil.rmtree(p, ignore_errors=True)
            except OSError:
                pass
    return freed


def ensure_space(paths: config.Paths, need: int, what: str = "作業") -> None:
    """寫入前確認上限內仍有 need + 安全空間；不足先清暫存，再不足則拒絕。"""
    limit = config.hard_limit()
    margin = min(config.SAFETY_MARGIN_BYTES, limit // 20)

    def ok() -> bool:
        if dir_usage(paths.root) + need + margin > limit:
            return False
        try:
            return shutil.disk_usage(paths.root).free > need + margin
        except OSError:
            return True

    if ok():
        return
    clear_rebuildable(paths)
    if ok():
        return
    raise CapacityError(
        f"空間不足，已拒絕{what}：需要約 {need:,} bytes，"
        f"目前用量 {dir_usage(paths.root):,} / 上限 {limit:,} bytes。"
        "已先清除可重建暫存；請手動移出舊備份或截圖後重試。"
    )
