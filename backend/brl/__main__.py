"""啟動：python -m brl [--no-browser] [--data-dir PATH] [--port N]"""
from __future__ import annotations

import argparse
import threading
import webbrowser
from pathlib import Path

import uvicorn

from . import config
from .app import create_app


def main() -> None:
    ap = argparse.ArgumentParser(prog="brl", description="BTC Replay Lab 本機服務")
    ap.add_argument("--data-dir", type=Path, default=None)
    ap.add_argument("--port", type=int, default=config.PORT)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    app = create_app(a.data_dir)
    url = f"http://{config.HOST}:{a.port}/"
    print(f"BTC Replay Lab 已啟動：{url}\n資料目錄：{app.state.paths.root}\n關閉此視窗即可結束程式。")
    if not a.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=config.HOST, port=a.port, log_level="warning")  # 只綁定 loopback


if __name__ == "__main__":
    main()
