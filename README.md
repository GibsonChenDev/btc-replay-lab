# BTC Replay Lab v1.1

本機執行的 BTCUSDT 永續合約 K 線回放與模擬交易練習工具。使用 Binance 官方公開歷史資料，
純網頁介面（後端只綁定 `127.0.0.1`），不需帳號、不連交易所帳戶、不送出任何真實委託。

- 四圖同步回放（1m / 15m / 1H / 4H / 1D / 1W / 1M），RSI、交易時段、前日／週／月高低
- 繪圖工具（趨勢線、水平線、水平射線、垂直線、矩形、Fibonacci），跨週期錨點不漂移
- 模擬下單（市價／限價、SL／TP、部分平倉、價格提醒）、練習與正式兩種模式、績效報表
- 所有行情一律由後端以回放時間 T 截斷，前端拿不到 T 之後的資料（無 Look-ahead）

## 安裝與啟動（Windows 10 / 11）

1. 安裝 [Python 3.11 以上](https://www.python.org/downloads/)，安裝時勾選 **Add python.exe to PATH**。
2. 解壓縮本專案到任一資料夾（路徑建議不含特殊字元）。
3. 雙擊 **`start.bat`**。第一次會自動建立 `.venv` 並安裝套件（需要網路，約 1 分鐘），
   之後會自動開啟瀏覽器到 `http://127.0.0.1:8765/`。
4. 關閉黑色命令視窗即結束程式。

前端已預先建置在 `frontend/dist`，使用者不需要安裝 Node.js。
macOS / Linux 可執行 `./start.sh`（非首版正式支援平台）。

啟動參數：`start.bat --port 9000 --data-dir D:\brl-data --no-browser`

## 首次使用

1. 開啟後進入「資料」對話框，選擇下載範圍：**最近一年**（預設，約 27 個檔、42 MB、實測約 20–60 秒）
   或 **全部歷史**（2019-12-31 起，約 100 個檔、約 260 MB）。
2. 每個檔案都會比對官方 `.CHECKSUM`（SHA-256），通過才寫入。缺分鐘只標記、不補值。
3. 下載完成後按「新增回測」，選擇模式、起點、初始資金與成本，即可開始回放。
4. 之後按「更新」只會抓缺少的月檔／日檔，重複執行不會產生重複資料。

下載完成後可完全離線使用。

## 資料位置與容量

預設資料目錄為專案下的 `data/`（可用 `--data-dir` 或環境變數 `BRL_DATA_DIR` 指定）：

| 路徑 | 內容 | 可否重建 |
|---|---|---|
| `market.db` | 行情與衍生快取 | 可，重新下載即可 |
| `user.db` | 帳戶、策略、回測、繪圖、操作紀錄 | **不可**，請備份 |
| `backups/` | 每日自動備份（保留 3 份）與手動匯出 | — |
| `screenshots/` | Alt+S 截圖 | — |
| `tmp/`、`logs/` | 暫存與記錄 | 可清除 |

整個資料目錄硬上限 10 GB，寫入前會先檢查，超過即安全停止並提示。

## 快捷鍵

| 按鍵 | 功能 |
|---|---|
| Space | 播放 / 暫停 |
| → | Next Bar（作用中圖的下一個收盤邊界） |
| Shift + → | +1 分鐘 |
| Alt+T / H / J / V / R / F | 趨勢線 / 水平線 / 水平射線 / 垂直線 / 矩形 / Fibonacci |
| Esc | 取消繪圖、回到游標 |
| Delete | 刪除選取的繪圖物件 |
| Ctrl+Z / Ctrl+Y | 繪圖復原 / 重做（不可撤銷成交） |
| Ctrl+C / Ctrl+V | 複製 / 貼上繪圖物件 |
| Alt+S | 截圖 |
| 滑鼠右鍵 | 價格提醒、暫停價、預填限價單、物件操作、重設檢視 |

## 故障排除

| 狀況 | 處理 |
|---|---|
| `start.bat` 顯示找不到 Python | 安裝 Python 3.11+ 並勾選加入 PATH，重新開啟命令視窗 |
| 連接埠被占用 | `start.bat --port 9000` |
| 下載失敗 / 雜湊不符 | 已寫入的資料保留、壞檔不寫入；檢查網路後在「資料」按「更新」重試 |
| 無法連到 `data.binance.vision` | 設定環境變數 `BRL_BASE_URL=https://s3-ap-northeast-1.amazonaws.com/data.binance.vision/`（同一個官方儲存桶）後再啟動 |
| 資料有缺口 | 回放會停在缺口前；在「資料」按「修復」補下載，之後可從原處繼續 |
| 行情資料損壞 | 在「資料」清除可重建資料後重新下載，`user.db` 不受影響 |
| 回測提示「行情已變更」 | 該回測用過的區間內容與當時不同，回測會鎖定並排除於報表；未用到的區間變更不影響 |
| 要搬到新電腦 | 「備份」匯出 zip，新電腦下載相同行情後匯入 |

## 模型限制（首版簡化模型）

- 僅模擬，不含帳號、雲端、API Key、實盤交易。
- 訂單以成交價 1m OHLC 判斷，不使用標記價格；無排隊、深度與真實流動性。
- 不含資金費率。
- 全倉強平為簡化模型：整個帳戶餘額都是保證金；權益（餘額＋未實現損益）降到維持保證金（名目 × 固定 0.4%，Binance BTCUSDT 第一級距）時強平。以 1m 成交價判斷而非標記價格，不分級距、不模擬階梯減倉。強平後餘額歸零（穿倉不產生負餘額），回測結束。同一分鐘內 SL 比強平價更靠近進場價時先執行 SL，其餘情況一律採強平。加入此功能前建立的回測不套用強平。
- 同一分鐘 TP、SL 皆觸及時主帳採 SL，另記 TP 對照並計入不確定筆數。
- 盤中限價進場的同一分鐘內，無法證明先後時留倉並標記「未估」。

## 工程預設（規格未明定之處的選擇）

- 數量最小單位 0.001 BTC。每個回測可設 1–100 倍槓桿（建立後固定；介面預設 100 並記住上次的值）：保證金 = 名目 ÷ 槓桿，保證金加進場費不得超過餘額。下單面板可用「保證金佔餘額 %」自動換算數量。
- 亞洲時段不排除週末；倫敦、紐約及其開盤／Kill Zone 只在當地工作日出現。BTC 行情週末連續回放。
- 高週期一律由 1m 聚合；週線以週一 08:00（台北）為界，月線以每月 1 日 08:00（台北）為界，即 UTC 00:00。
- RSI 為 Wilder 平滑，預熱 50×週期，數值不因載入視窗大小而改變；未收盤當根為暫定值。
- 官方高週期抽驗：Binance 的 `1w` 月檔只提供到 2024-01、`1mo` 只到 2023-12，較新月份僅能抽驗 15m／4H／1D。

## 開發與測試

```bash
# 後端
python -m venv .venv && .venv/bin/pip install -r backend/requirements-dev.txt
cd backend && ../.venv/bin/python -m pytest -q                 # 全部（含 2 項真實網路測試）
cd backend && ../.venv/bin/python -m pytest -q -m "not network" # 離線可跑

# 前端
cd frontend && npm ci && npm run build

# 瀏覽器端到端（Playwright，會透過介面下載真實資料）
node e2e/run.cjs
# 效能量測
.venv/bin/python scripts/perf_t14.py --data-dir <含行情的資料目錄>
node e2e/perf.cjs
```

目錄：`backend/brl`（FastAPI + SQLite，撮合引擎 `engine.py` 為純函式）、`frontend/src`（React + Lightweight Charts）、
`backend/tests`（T01–T13 自動化測試）、`e2e`（瀏覽器驗收）、`docs/ACCEPTANCE.md`（實際驗收結果）。

## 授權與資料來源

圖表使用 [TradingView Lightweight Charts™](https://www.tradingview.com/)（Apache-2.0）。
其餘相依套件皆為 MIT / BSD / Apache-2.0，未使用任何付費元件，清單見 `NOTICE` 與 `licenses/`。
行情來自 Binance 公開歷史資料 <https://data.binance.vision/>，於使用者本機下載，本專案不隨附行情。
