#!/usr/bin/env bash
# macOS / Linux 啟動（非首版正式支援平台，供開發與測試使用）
set -e
cd "$(dirname "$0")"
[ -x .venv/bin/python ] || { python3 -m venv .venv; .venv/bin/pip install -r backend/requirements.txt; }
PYTHONPATH=backend exec .venv/bin/python -m brl "$@"
