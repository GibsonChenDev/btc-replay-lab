"""FastAPI 應用：單一本機服務，只綁定 loopback，並由後端提供打包好的前端。"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, backup, config, downloader, reports, storage
from .marketdb import Market
from .service import ApiError, Service
from .timeutil import TimeframeError

log = logging.getLogger("brl")
_ALLOWED_HOST = re.compile(r"^(127\.0\.0\.1|localhost)(:\d+)?$")
_ALLOWED_ORIGIN = re.compile(r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$")
_SAFE_NAME = re.compile(r"^[A-Za-z0-9._-]+$")


def create_app(data_dir: Path | None = None, static_dir: Path | None = None) -> FastAPI:
    paths = config.Paths(data_dir or config.default_data_dir())
    paths.ensure()
    if not any(isinstance(h, RotatingFileHandler) for h in log.handlers):
        h = RotatingFileHandler(paths.logs / "app.log", maxBytes=config.LOG_MAX_BYTES, backupCount=2, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        log.addHandler(h)
        log.setLevel(logging.INFO)
    storage.clear_rebuildable(paths)  # 啟動時清掉上次殘留的下載 / 匯入暫存
    market = Market(paths.market_db)
    svc = Service(paths.user_db, market)
    job = downloader.Job()
    startup = {"auto_backup": None, "auto_backup_error": None}
    try:
        p = backup.auto_backup(paths, market)
        startup["auto_backup"] = p.name if p else None
    except Exception as e:  # noqa: BLE001
        startup["auto_backup_error"] = str(e)
        log.warning("auto backup failed: %s", e)

    app = FastAPI(title="BTC Replay Lab", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.paths, app.state.market, app.state.svc, app.state.job = paths, market, svc, job

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # 只接受本機來源：防止其他網站或 DNS rebinding 存取本機服務
        host = request.headers.get("host", "")
        origin = request.headers.get("origin")
        if not _ALLOWED_HOST.match(host) or (origin and not _ALLOWED_ORIGIN.match(origin)):
            return JSONResponse({"error": "來源不被允許"}, status_code=403)
        resp = await call_next(request)
        if request.url.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.exception_handler(ApiError)
    async def api_err(_req, e: ApiError):
        return JSONResponse({"error": e.msg, **e.extra}, status_code=e.status)

    @app.exception_handler(TimeframeError)
    async def tf_err(_req, e: TimeframeError):
        return JSONResponse({"error": str(e)}, status_code=400)

    @app.exception_handler(storage.CapacityError)
    async def cap_err(_req, e):
        return JSONResponse({"error": str(e)}, status_code=507)

    @app.exception_handler(backup.BackupError)
    async def bk_err(_req, e):
        return JSONResponse({"error": str(e)}, status_code=400)

    @app.exception_handler(Exception)
    async def any_err(req: Request, e: Exception):
        log.exception("unhandled error on %s %s", req.method, req.url.path)
        return JSONResponse({"error": f"內部錯誤：{type(e).__name__}: {e}（詳見 data/logs/app.log）"}, status_code=500)

    async def body(request: Request) -> dict:
        try:
            b = await request.json()
        except Exception:  # noqa: BLE001
            b = {}
        return b if isinstance(b, dict) else {}

    # ---------------------------------------------------------------- 系統
    @app.get("/api/status")
    def status():
        return {"version": __version__, "data_dir": str(paths.root), "startup": startup,
                "usage": storage.usage_breakdown(paths)}

    @app.get("/api/settings")
    def get_settings():
        return svc.get_settings()

    @app.put("/api/settings/{key}")
    async def put_setting(key: str, request: Request):
        b = await body(request)
        svc.put_setting(key, b.get("value"))
        return {"ok": True}

    # ---------------------------------------------------------------- 行情資料
    def affected_backtests(days: list[str]) -> list[dict]:
        from .timeutil import from_ymd
        ds = [from_ymd(d) for d in days]
        if not ds:
            return []
        q = ",".join("?" * len(ds))
        return [dict(r) for r in svc.conn().execute(
            f"SELECT DISTINCT b.id,b.name,b.mode FROM backtest_days d JOIN backtests b ON b.id=d.backtest_id WHERE d.day IN ({q})", ds)]

    @app.get("/api/data/status")
    def data_status():
        mc = market.conn()
        conflicts = []
        for r in mc.execute("SELECT id,key,days,rows,sample,detected_at FROM conflicts WHERE status='pending'"):
            days = r[2].split(",")
            conflicts.append({"id": r[0], "key": r[1], "days": days, "rows": r[3], "sample": r[4],
                              "detected_at": r[5], "affected_backtests": affected_backtests(days)})
        meta = dict(mc.execute("SELECT k,v FROM meta").fetchall())
        checks = [dict(zip(("tf", "period", "checked_at", "bars", "compared", "mismatches", "detail"), r))
                  for r in mc.execute("SELECT tf,period,checked_at,bars,compared,mismatches,detail FROM tf_checks ORDER BY id DESC LIMIT 25")]
        return {"coverage": market.coverage(), "usage": storage.usage_breakdown(paths), "job": job.snapshot(),
                "conflicts": conflicts, "meta": meta, "tf_checks": checks,
                "sources": mc.execute("SELECT COUNT(*) FROM sources").fetchone()[0]}

    @app.post("/api/data/download")
    async def data_download(request: Request):
        b = await body(request)
        scope = b.get("scope", "year")
        if scope not in ("year", "all", "update"):
            raise ApiError(400, "無效的下載範圍")
        try:
            return job.start(market, paths, scope, repair=bool(b.get("repair")),
                             confirm_replace=bool(b.get("confirm_replace")))
        except downloader.DownloadError as e:
            raise ApiError(409, str(e)) from e

    @app.post("/api/data/cancel")
    def data_cancel():
        job.cancel.set()
        return {"ok": True}

    _verify_lock = threading.Lock()

    @app.post("/api/data/verify_tf")
    async def data_verify(request: Request):
        b = await body(request)
        month = b.get("month", "")
        if not re.fullmatch(r"\d{4}-\d{2}", month):
            raise ApiError(400, "月份格式為 YYYY-MM")
        if job.running() or not _verify_lock.acquire(blocking=False):
            raise ApiError(409, "已有連網作業進行中")
        try:
            return {"results": downloader.verify_higher_tf(market, paths, month)}
        finally:
            _verify_lock.release()

    @app.post("/api/data/cleanup")
    def data_cleanup():
        if job.running():
            raise ApiError(409, "下載進行中，無法清理暫存")
        return {"freed": storage.clear_rebuildable(paths)}

    # ---------------------------------------------------------------- 帳戶 / 策略
    @app.get("/api/accounts")
    def accounts():
        return svc.accounts()

    @app.post("/api/accounts")
    async def create_account(request: Request):
        return svc.create_account((await body(request)).get("name", ""))

    @app.get("/api/strategies")
    def strategies():
        return svc.strategies()

    @app.post("/api/strategies")
    async def save_strategy(request: Request):
        return svc.save_strategy(await body(request))

    # ---------------------------------------------------------------- 回測
    @app.get("/api/backtests")
    def backtests():
        return svc.list_backtests()

    @app.post("/api/backtests")
    async def create_backtest(request: Request):
        storage.ensure_space(paths, 5_000_000, "建立回測")
        return svc.create_backtest(await body(request))

    @app.get("/api/backtests/{bid}")
    def backtest(bid: str):
        return svc.snapshot(bid)

    @app.delete("/api/backtests/{bid}")
    def delete_backtest(bid: str):
        svc.delete_backtest(bid)
        return {"ok": True}

    @app.post("/api/backtests/{bid}/advance")
    async def advance(bid: str, request: Request):
        return svc.advance(bid, await body(request))

    @app.post("/api/backtests/{bid}/op")
    async def op(bid: str, request: Request):
        return svc.apply_op(bid, await body(request))

    @app.post("/api/backtests/{bid}/rewind")
    async def rewind(bid: str, request: Request):
        return svc.rewind(bid, await body(request))

    @app.put("/api/backtests/{bid}/config")
    async def bt_config(bid: str, request: Request):
        return svc.set_config(bid, await body(request))

    @app.put("/api/backtests/{bid}/end")
    async def bt_end(bid: str, request: Request):
        b = await body(request)
        return svc.extend(bid, b.get("end_T"))

    @app.get("/api/backtests/{bid}/klines")
    def klines(bid: str, tf: str, before: int | None = None, limit: int = 300, rsi: int | None = None,
               rsi_live: int = 1):
        if rsi is not None and not 2 <= rsi <= 500:
            raise ApiError(400, "RSI 期間必須在 2–500 之間")
        return svc.klines(bid, tf, before, limit, rsi, bool(rsi_live))

    @app.get("/api/backtests/{bid}/sessions")
    def session_data(bid: str, start: int, end: int):
        return svc.session_data(bid, start, end)

    @app.get("/api/reports")
    def report(mode: str = "formal", account_id: str | None = None, strategy_id: str | None = None,
               strategy_version_id: str | None = None, backtest_id: str | None = None,
               start: int | None = None, end: int | None = None, group_by: str | None = None):
        return reports.build(svc, {"mode": mode, "account_id": account_id, "strategy_id": strategy_id,
                                   "strategy_version_id": strategy_version_id, "backtest_id": backtest_id,
                                   "from": start, "to": end, "group_by": group_by})

    # ---------------------------------------------------------------- 備份 / 截圖
    @app.get("/api/backups")
    def backups():
        return backup.list_backups(paths)

    @app.post("/api/export")
    def export():
        name = f"btc-replay-lab-export-{time.strftime('%Y%m%d-%H%M%S')}.zip"
        backup.make_archive(paths, market, paths.backups / name)
        return {"name": name, "url": f"/files/backups/{name}"}

    @app.post("/api/import/inspect")
    async def import_inspect(request: Request):
        data = await request.body()
        if len(data) > 500_000_000:
            raise ApiError(413, "檔案過大")
        storage.ensure_space(paths, len(data) * 4, "匯入")
        up = paths.tmp / f"upload-{int(time.time() * 1000)}.zip"
        up.write_bytes(data)
        try:
            rep = backup.inspect(paths, market, up)
        finally:
            up.unlink(missing_ok=True)
        app.state.import_plans = getattr(app.state, "import_plans", {})
        if rep["ok"]:
            app.state.import_plans[rep["token"]] = rep.get("plan", {})
        return rep

    @app.post("/api/import/apply")
    async def import_apply(request: Request):
        b = await body(request)
        plans = getattr(app.state, "import_plans", {})
        token = b.get("token", "")
        if token not in plans:
            raise ApiError(400, "匯入暫存已失效，請重新選擇檔案")
        return backup.apply(paths, market, svc, token, plans.pop(token))

    @app.post("/api/screenshots")
    async def screenshot(request: Request):
        data = await request.body()
        if not data.startswith(b"\x89PNG") or len(data) > 30_000_000:
            raise ApiError(400, "截圖格式無效")
        storage.ensure_space(paths, len(data), "儲存截圖")
        name = f"shot-{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 1000:03d}.png"
        (paths.screenshots / name).write_bytes(data)
        return {"name": name, "url": f"/files/screenshots/{name}"}

    @app.get("/files/{kind}/{name}")
    def files(kind: str, name: str):
        if kind not in ("backups", "screenshots") or not _SAFE_NAME.match(name):
            raise ApiError(404, "找不到檔案")
        p = getattr(paths, kind) / name
        if not p.is_file():
            raise ApiError(404, "找不到檔案")
        return FileResponse(p, filename=name)

    # ---------------------------------------------------------------- 前端
    sd = static_dir or Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if (sd / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=sd / "assets"), name="assets")

        @app.get("/{path:path}")
        def spa(path: str):
            f = (sd / path).resolve()
            if path and f.is_file() and sd.resolve() in f.parents:
                return FileResponse(f)
            return FileResponse(sd / "index.html", headers={"Cache-Control": "no-store"})
    else:
        @app.get("/")
        def no_front():
            return JSONResponse({"error": "找不到前端檔案（frontend/dist）。請先執行 npm run build。"}, status_code=503)

    return app
