@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
where py >nul 2>nul && (set "PY=py -3") || (set "PY=python")
%PY% -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" 2>nul
if errorlevel 1 (
  echo [錯誤] 找不到 Python 3.11 以上版本。
  echo 請至 https://www.python.org/downloads/ 安裝，安裝時勾選 "Add python.exe to PATH"，再重新執行本檔。
  pause
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  echo 建立虛擬環境 .venv ...
  %PY% -m venv .venv || (echo [錯誤] 建立虛擬環境失敗 & pause & exit /b 1)
)
echo 安裝相依套件（需要網路，只需一次）...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r backend\requirements.txt
if errorlevel 1 (echo [錯誤] 套件安裝失敗，請檢查網路後重試。 & pause & exit /b 1)
echo.
echo 安裝完成。之後請直接雙擊 start.bat 啟動。
if /i not "%~1"=="/nopause" pause
