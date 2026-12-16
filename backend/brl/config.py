"""集中設定。所有路徑都在單一資料目錄之下。"""
from __future__ import annotations

import os
from pathlib import Path

HARD_LIMIT_BYTES = 10_000_000_000  # 規格 §2：總資料硬上限
SAFETY_MARGIN_BYTES = 200_000_000  # 預留提交 / 回滾空間
MAX_ZIP_BYTES = 200_000_000  # 單一壓縮檔下載上限
MAX_CSV_BYTES = 400_000_000  # 單一 CSV 解壓串流上限
WAL_LIMIT_BYTES = 64_000_000
LOG_MAX_BYTES = 5_000_000
AUTO_BACKUP_KEEP = 3

SYMBOL = "BTCUSDT"
# 官方檔案根網址與清單端點（data.binance.vision 網站本身即以此 S3 端點列出檔案）
BASE_URL = os.environ.get("BRL_BASE_URL", "https://data.binance.vision/")
LIST_URL = os.environ.get(
    "BRL_LIST_URL", "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
)
HOST = "127.0.0.1"
PORT = int(os.environ.get("BRL_PORT", "8765"))


def hard_limit() -> int:
    # 僅供測試縮小上限；正式執行不得超過規格硬上限
    v = os.environ.get("BRL_LIMIT_BYTES")
    return min(int(v), HARD_LIMIT_BYTES) if v else HARD_LIMIT_BYTES


def default_data_dir() -> Path:
    env = os.environ.get("BRL_DATA_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "data"


class Paths:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.market_db = self.root / "market.db"
        self.user_db = self.root / "user.db"
        self.tmp = self.root / "tmp"
        self.backups = self.root / "backups"
        self.screenshots = self.root / "screenshots"
        self.logs = self.root / "logs"
        self.exports = self.root / "exports"

    def ensure(self) -> None:
        for p in (self.root, self.tmp, self.backups, self.screenshots, self.logs, self.exports):
            p.mkdir(parents=True, exist_ok=True)
