"""T01、T10：真實檔下載與校驗、失敗安全停止、離線回放、備份還原、容量。"""
import hashlib
import io
import json
import shutil
import time
import zipfile

import httpx
import pytest

from brl import backup, config, downloader, storage
from brl.marketdb import ImportConflict, ImportRejected, parse_csv_lines
from brl.service import ApiError
from conftest import DAY, MIN, Env, bar, ms, wave

D0 = ms("2024-03-04 00:00")


def table_state(env):
    c = env.market.conn()
    return (c.execute("SELECT COUNT(*), SUM(o), SUM(v) FROM klines").fetchone(),
            c.execute("SELECT COUNT(*) FROM agg_1h").fetchone(), c.execute("SELECT day,rows,hash,status FROM days ORDER BY day").fetchall())


# ------------------------------------------------------------------ T01（真實官方檔）
@pytest.mark.network
def test_t01_real_monthly_and_daily_download_checksum_idempotent(env, monkeypatch):
    real_list = downloader.list_remote

    def limited(client, kind, interval="1m"):
        full = real_list(client, kind, interval)
        assert len(full) > 60                                    # 官方清單可列出（探測最早可取得資料）
        keep = ["BTCUSDT-1m-2024-02.zip"] if kind == "monthly" else ["BTCUSDT-1m-2024-03-01.zip", "BTCUSDT-1m-2024-03-02.zip"]
        return {k: full[k] for k in keep}
    monkeypatch.setattr(downloader, "list_remote", limited)
    job = downloader.Job()
    job.start(env.market, env.paths, "all")
    while job.running():
        time.sleep(0.2)
    s = job.snapshot()
    assert s["status"] == "done" and s["total"] == 3 and not s["errors"], s
    cov = env.market.coverage()
    assert cov["rows"] == (29 + 2) * 1440 and cov["gaps"] == [] and cov["incomplete_days"] == []   # 2024-02 為閏月 29 天
    assert cov["first"] == ms("2024-02-01 00:00") and cov["latest_complete_day"] == ms("2024-03-02 00:00")
    src = env.market.conn().execute("SELECT key,sha256,kind,rows FROM sources ORDER BY key").fetchall()
    assert [r[2] for r in src] == ["daily", "daily", "monthly"] and all(len(r[1]) == 64 for r in src)
    assert list(env.paths.tmp.iterdir()) == []                   # 驗證入庫後清除暫存 ZIP
    r0 = env.market.minutes(ms("2024-02-01 00:00"), ms("2024-02-01 00:01"))[0]
    assert r0[1] > 0 and r0[2] >= r0[1] >= r0[3]
    before = table_state(env)
    # 重複更新：不增加重複列
    job.start(env.market, env.paths, "update")
    while job.running():
        time.sleep(0.2)
    assert job.snapshot()["status"] == "done" and job.snapshot()["total"] == 0
    assert table_state(env) == before
    # 同一份官方檔重新匯入（例如日檔改月檔但資料相同）：全部判為相同重複
    with downloader._client() as c:
        tmp, sha = downloader.fetch_verified(c, env.paths, "daily", "1m", "BTCUSDT-1m-2024-03-01.zip", None)
        rep = env.market.import_rows(downloader.read_zip_rows(tmp), "again", sha, "daily")
        tmp.unlink()
    assert rep["inserted"] == 0 and rep["replaced"] == 0 and rep["duplicates"] == 1440
    assert table_state(env) == before


@pytest.mark.network
def test_t04_real_higher_timeframes_match_official(env):
    """抽驗官方 15m、4H、1D、1W、1M：以真實 1m 聚合後逐根比對 OHLCV、成交額、筆數、主動買入量。"""
    with downloader._client() as c:
        for ym in ("2023-11", "2023-12", "2024-01"):   # 官方 1w / 1mo 月檔只發布到 2024-01 / 2023-12
            tmp, sha = downloader.fetch_verified(c, env.paths, "monthly", "1m", f"BTCUSDT-1m-{ym}.zip", None)
            env.market.import_rows(downloader.read_zip_rows(tmp), f"monthly/{ym}", sha, "monthly")
            tmp.unlink()
    res = {r["tf"]: r for r in downloader.verify_higher_tf(env.market, env.paths, "2023-12")}
    assert res["15m"]["compared"] == 31 * 96 and res["4H"]["compared"] == 31 * 6 and res["1D"]["compared"] == 31
    assert res["1W"]["compared"] >= 4 and res["1M"]["compared"] == 1
    for tf, r in res.items():
        assert r["mismatches"] == 0, (tf, r["detail"])
    print("\nT04 官方高週期抽驗 2023-12：", json.dumps({k: (v["compared"], v["mismatches"]) for k, v in res.items()}))


# ------------------------------------------------------------------ T01（失敗情境，本機模擬官方伺服器）
def _zip_bytes(rows, header=True):
    buf = io.StringIO()
    if header:
        buf.write("open_time,open,high,low,close,volume,close_time,quote_volume,count,taker_buy_volume,taker_buy_quote_volume,ignore\n")
    for r in rows:
        buf.write(f"{r[0]},{r[1]/1e6},{r[2]/1e6},{r[3]/1e6},{r[4]/1e6},{r[5]/1e6},{r[0]+59999},{r[6]/1e6},{r[7]},{r[8]/1e6},{r[9]/1e6},0\n")
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as f:
        f.writestr("x.csv", buf.getvalue())
    return z.getvalue()


def _mock_client(files: dict[str, bytes], bad_checksum: set[str] = frozenset()):
    def handler(req: httpx.Request) -> httpx.Response:
        name = req.url.path.rsplit("/", 1)[1]
        if name.endswith(".CHECKSUM"):
            base = name[:-9]
            if base not in files:
                return httpx.Response(404)
            sha = hashlib.sha256(files[base]).hexdigest()
            if base in bad_checksum:
                sha = "0" * 64
            return httpx.Response(200, text=f"{sha}  {base}\n")
        return httpx.Response(200, content=files[name]) if name in files else httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler))


def _run_job(env, monkeypatch, files, daily_names, bad=frozenset(), scope="all", **kw):
    monkeypatch.setattr(downloader, "_client", lambda: _mock_client(files, bad))
    monkeypatch.setattr(downloader, "list_remote", lambda c, kind, interval="1m": {} if kind == "monthly" else {n: len(files[n]) for n in daily_names})
    monkeypatch.setattr(downloader.time, "sleep", lambda s: None)
    job = downloader.Job()
    job.start(env.market, env.paths, scope, **kw)
    job.thread.join(30)
    return job.snapshot()


def test_t01_bad_hash_stops_safely(env, monkeypatch):
    d1, d2 = wave(D0, 1440), wave(D0 + DAY, 1440, seed=1)
    files = {"BTCUSDT-1m-2024-03-04.zip": _zip_bytes(d1), "BTCUSDT-1m-2024-03-05.zip": _zip_bytes(d2)}
    s = _run_job(env, monkeypatch, files, list(files), bad={"BTCUSDT-1m-2024-03-05.zip"})
    assert s["status"] == "error" and "SHA-256 不符" in s["errors"][0]
    assert env.market.coverage()["rows"] == 1440                 # 第一檔正確資料保留，壞檔未寫入
    assert list(env.paths.tmp.iterdir()) == []
    # 可重試：官方檔修正後續傳
    s = _run_job(env, monkeypatch, files, list(files))
    assert s["status"] == "done" and s["total"] == 1 and env.market.coverage()["rows"] == 2880


def test_t01_missing_minutes_are_flagged_not_filled(env, monkeypatch):
    rows = [r for r in wave(D0, 1440) if not (D0 + 100 * MIN <= r[0] < D0 + 103 * MIN)]
    files = {"BTCUSDT-1m-2024-03-04.zip": _zip_bytes(rows, header=False)}     # 舊格式無表頭也能辨認
    s = _run_job(env, monkeypatch, files, list(files))
    assert s["status"] == "done" and s["reports"][0]["gaps"] == 1
    cov = env.market.coverage()
    assert cov["rows"] == 1437 and cov["latest_complete_day"] is None        # 不補值、不插值
    assert cov["incomplete_days"][0]["missing"] == [[D0 + 100 * MIN, D0 + 103 * MIN]]
    assert env.market.minutes(D0 + 100 * MIN, D0 + 103 * MIN) == []
    bid = env.backtest(D0 + 60 * MIN)["id"]
    r = env.adv(bid, minutes=120)
    assert r["T"] == D0 + 100 * MIN and r["stop"]["reason"] == "gap"         # 回放停在缺口前
    k = env.svc.klines(env.backtest(D0 + 200 * MIN)["id"], "15m", None, 20, None, True)
    assert [b[7] for b in k["bars"] if b[0] == D0 + 90 * MIN] == [1]         # 含缺漏的 K 有標示


def test_t01_conflicting_rows_are_quarantined_then_repaired_atomically(env, monkeypatch):
    good = wave(D0, 1440)
    env.load(good, key="daily/orig")
    bid = env.backtest(D0 + 60 * MIN, mode="formal")["id"]
    env.adv(bid, minutes=30)
    before = table_state(env)
    changed = list(good)
    changed[70] = bar(good[70][0], 500, 600, 400, 550, 9)       # 01:10：落在回測已播放的區間內
    files = {"BTCUSDT-1m-2024-03-04.zip": _zip_bytes(changed)}
    # 一般下載不會重抓已有的日；以修復模式重新取得官方資料
    env.market.conn().execute("INSERT INTO conflicts(key,sha256,days,rows,sample,detected_at) VALUES('x','0','2024-03-04',1,'',0)")
    s = _run_job(env, monkeypatch, files, list(files), scope="update", repair=True, confirm_replace=False)
    assert s["status"] == "done" and len(s["conflicts"]) == 1 and s["conflicts"][0]["days"] == ["2024-03-04"]
    assert table_state(env) == before                           # 未確認前完全不寫入
    pend = env.market.conn().execute("SELECT key,days,rows FROM conflicts WHERE status='pending'").fetchall()
    assert any(p[1] == "2024-03-04" and p[2] == 1 for p in pend)
    with pytest.raises(ImportConflict):
        env.market.import_rows(sorted(changed), "direct", "0" * 64, "daily")
    assert env.svc.snapshot(bid)["data_issues"] == []
    # 使用者確認修復 → 原子替換、清除衍生值
    s = _run_job(env, monkeypatch, files, list(files), scope="update", repair=True, confirm_replace=True)
    assert s["status"] == "done" and s["reports"][0]["replaced"] == 1
    assert env.market.minutes(good[70][0], good[70][0] + MIN)[0][1] == 500_000_000
    h = env.market.conn().execute("SELECT h FROM agg_1h WHERE open_time=?", (good[70][0] - good[70][0] % 3600_000,)).fetchone()[0]
    assert h == 600_000_000
    # 舊回測保留原報告但禁止直接續播
    snap = env.svc.snapshot(bid)
    assert snap["data_issues"][0]["problem"] == "changed"
    with pytest.raises(ApiError) as e:
        env.adv(bid, minutes=1)
    assert e.value.status == 409 and env.svc.snapshot(bid)["T"] == snap["T"]
    from brl import reports
    assert reports.build(env.svc, {"mode": "formal"})["excluded"][0]["id"] == bid    # 受影響結果不列入正式績效
    # 只改到回測沒用過的分鐘（同一日稍後）→ 不算不符，可續播
    bid2 = env.backtest(D0 + 100 * MIN, mode="formal")["id"]
    env.adv(bid2, minutes=10)
    later = list(changed)
    later[900] = bar(good[900][0], 300, 310, 290, 305, 3)
    env.market.import_rows(sorted(later), "later", "0" * 64, "daily", replace=True)
    assert env.svc.snapshot(bid2)["data_issues"] == [] and env.adv(bid2, minutes=5)["advanced"] == 5


def test_t01_invalid_rows_reject_whole_file(env):
    good = wave(D0, 100)
    env.load(good)
    before = table_state(env)
    t = D0 + 200 * MIN
    cases = {
        "low>open": f"{t},100,101,100.5,100.2,1,{t+59999},100,1,0.5,50,0",
        "neg volume": f"{t},100,101,99,100,-1,{t+59999},100,1,0.5,50,0",
        "misaligned": f"{t+1000},100,101,99,100,1,{t+59999},100,1,0.5,50,0",
        "nan": f"{t},NaN,101,99,100,1,{t+59999},100,1,0.5,50,0",
        "short": f"{t},100,101",
        "zero price": f"{t},0,101,0,100,1,{t+59999},100,1,0.5,50,0",
    }
    ok = f"{t+MIN},100,101,99,100,1,{t+MIN+59999},100,1,0.5,50,0"
    for name, line in cases.items():
        with pytest.raises(ImportRejected):
            env.market.import_rows(parse_csv_lines([ok, line]), "bad", "0" * 64, "daily")
        assert table_state(env) == before, name
    with pytest.raises(ImportRejected):       # 檔內同分鐘不同內容
        parse_csv_lines([ok, ok.replace(",101,", ",102,")])
    assert len(parse_csv_lines([ok, ok])) == 1                    # 相同重複 → 去重
    us = parse_csv_lines([f"{t*1000},100,101,99,100,1,{t*1000+59999999},100,1,0.5,50,0"])
    assert us[0][0] == t                                          # 微秒時間單位統一為毫秒
    # 寫入中途失敗 → 整檔回滾
    rows = parse_csv_lines([ok])
    orig = env.market._rebuild_derived
    env.market._rebuild_derived = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    with pytest.raises(RuntimeError):
        env.market.import_rows(rows, "boom", "0" * 64, "daily")
    env.market._rebuild_derived = orig
    assert table_state(env) == before


def test_t01_capacity_limit_stops_safely(env, monkeypatch):
    env.load(wave(D0, 1440))
    before = table_state(env)
    files = {"BTCUSDT-1m-2024-03-05.zip": _zip_bytes(wave(D0 + DAY, 1440))}
    monkeypatch.setenv("BRL_LIMIT_BYTES", str(storage.dir_usage(env.paths.root) + 1000))
    (env.paths.tmp / "leftover.part").write_bytes(b"x" * 500)      # 可重建暫存：會先被清除
    s = _run_job(env, monkeypatch, files, list(files))
    assert s["status"] == "error" and "空間不足" in s["errors"][0]
    assert table_state(env) == before and not (env.paths.tmp / "leftover.part").exists()
    with pytest.raises(storage.CapacityError):
        backup.make_archive(env.paths, env.market, env.paths.backups / "x.zip")
    assert list(env.paths.backups.iterdir()) == []                 # 不可自動刪除使用者資料，也沒留下半成品
    assert config.hard_limit() <= config.HARD_LIMIT_BYTES == 10_000_000_000


def test_download_plan_prefers_monthly_then_daily(env):
    monthly = {"BTCUSDT-1m-2024-02.zip": 1}
    daily = {f"BTCUSDT-1m-2024-{m:02d}-{d:02d}.zip": 1 for m, d in [(1, 31), (2, 1), (2, 2), (3, 1), (3, 2)]}
    plan = downloader.make_plan(env.market, monthly, daily, "all")
    assert [p["name"][11:-4] for p in plan] == ["2024-02", "2024-01-31", "2024-03-01", "2024-03-02"]
    assert downloader.file_url("monthly", "1m", "BTCUSDT-1m-2024-02.zip").endswith(
        "data/futures/um/monthly/klines/BTCUSDT/1m/BTCUSDT-1m-2024-02.zip")
    assert downloader.OFFICIAL_TF["1M"] == "1mo"                   # UI 的 1M 不可直接當檔名


# ------------------------------------------------------------------ T10
def test_t10_offline_start_and_full_replay(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from brl.app import create_app
    e = Env(tmp_path / "data")
    e.load(wave(D0 - DAY, 3 * 1440))
    e.svc.close(); e.market.close()

    def no_net(*a, **k):
        raise AssertionError("離線情境不應建立任何連線")
    monkeypatch.setattr(httpx, "Client", no_net)
    monkeypatch.setattr(httpx.Client, "__init__", no_net, raising=False)
    import socket
    real_connect = socket.socket.connect
    monkeypatch.setattr(socket.socket, "connect", lambda self, addr: (_ for _ in ()).throw(OSError("offline")) if addr[0] not in ("127.0.0.1", "testserver") else real_connect(self, addr))
    app = create_app(tmp_path / "data", static_dir=tmp_path / "nostatic")
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    acc = c.get("/api/accounts").json()[0]["id"]
    ver = c.get("/api/strategies").json()[0]["versions"][0]["id"]
    bt = c.post("/api/backtests", json={"mode": "formal", "account_id": acc, "strategy_version_id": ver, "initial": "1000",
                                        "select": {"kind": "datetime", "datetime": "2024-03-04T09:00"}}).json()
    bid, v = bt["id"], bt["state_version"]
    r = c.post(f"/api/backtests/{bid}/op", json={"type": "place_order", "op_id": "o1", "state_version": v,
                                                 "payload": {"side": "long", "order_type": "market", "qty": "1"}}).json()
    c.put(f"/api/backtests/{bid}/config", json={"pause": {"market_fill": False}})
    r = c.post(f"/api/backtests/{bid}/advance", json={"state_version": r["state_version"], "minutes": 1440}).json()
    assert r["advanced"] == 1440 and r["position"] is not None
    for tf in ("1m", "15m", "4H", "1D"):
        assert c.get(f"/api/backtests/{bid}/klines?tf={tf}&rsi=14").json()["bars"]
    assert c.get(f"/api/backtests/{bid}/sessions?start={D0}&end={D0 + DAY}").status_code == 200
    assert c.get("/api/reports?mode=formal").status_code == 200
    assert c.get("/api/data/status").json()["coverage"]["rows"] == 3 * 1440
    # 只接受本機來源
    assert c.get("/api/status", headers={"host": "evil.example"}).status_code == 403
    assert c.post("/api/accounts", json={"name": "x"}, headers={"origin": "https://evil.example"}).status_code == 403
    assert c.get("/files/backups/..%2Fuser.db").status_code in (403, 404)


def test_t10_backup_restore_to_new_dir_and_corrupt_backup(make_env, tmp_path):
    a = make_env("a")
    rows = wave(D0 - DAY, 3 * 1440)
    a.load(rows)
    bid = a.backtest(D0 + 60 * MIN, mode="formal")["id"]
    a.op(bid, "place_order", {"side": "short", "order_type": "market", "qty": "1", "sl": "200"})
    a.pause(bid, market_fill=False)
    a.adv(bid, minutes=90)
    a.op(bid, "draw_put", {"drawing": {"id": "z", "type": "vline", "points": [{"t": D0, "p": 1}], "color": "#fff", "width": 1}})
    want = json.dumps({k: v for k, v in a.svc.snapshot(bid).items()}, sort_keys=True)
    z = backup.make_archive(a.paths, a.market, tmp_path / "good.zip")
    with zipfile.ZipFile(z) as f:
        man = json.loads(f.read("manifest.json"))
        assert set(f.namelist()) == {"user.db", "manifest.json"}        # 不重複打包行情
    assert man["sources"] and man["user_db_sha256"]
    # 還原至有相同行情的新目錄
    b = make_env("b")
    shutil.copy(a.paths.market_db, b.paths.market_db)
    for ext in ("-wal", "-shm"):
        p = a.paths.root / ("market.db" + ext)
        if p.exists():
            shutil.copy(p, b.paths.root / ("market.db" + ext))
    b = Env(b.paths.root)
    rep = backup.inspect(b.paths, b.market, z)
    assert rep["ok"] and not rep["market_issues"]
    out = backup.apply(b.paths, b.market, b.svc, rep["token"], rep["plan"])
    assert (b.paths.backups / out["pre_import_backup"]).exists()       # 覆蓋前先備份
    assert json.dumps(b.svc.snapshot(bid), sort_keys=True) == want
    assert b.adv(bid, minutes=10)["advanced"] == 10
    # 空白目錄（沒有行情）：可還原但僅可檢視
    c = make_env("c")
    rep = backup.inspect(c.paths, c.market, z)
    assert rep["ok"] and rep["market_issues"]
    backup.apply(c.paths, c.market, c.svc, rep["token"], rep["plan"])
    snap = c.svc.snapshot(bid)
    assert snap["trades"] and snap["data_issues"][0]["problem"] == "missing"
    with pytest.raises(ApiError):
        c.adv(bid, minutes=1)
    c.load(rows)                                                        # 下載核對相符後才能續播
    assert c.svc.snapshot(bid)["data_issues"] == [] and c.adv(bid, minutes=1)["advanced"] == 1
    # 損壞備份不影響原資料
    raw = z.read_bytes()
    variants = {"truncated": raw[: len(raw) // 2], "flipped": raw[:200] + bytes([raw[200] ^ 0xFF]) + raw[201:], "garbage": b"not a zip at all"}
    tampered = io.BytesIO()
    with zipfile.ZipFile(z) as src, zipfile.ZipFile(tampered, "w") as dst:
        dst.writestr("manifest.json", src.read("manifest.json"))
        dst.writestr("user.db", src.read("user.db")[:-100] + b"\0" * 100)
    variants["db tampered"] = tampered.getvalue()
    before = json.dumps(a.svc.snapshot(bid), sort_keys=True)
    for name, data in variants.items():
        p = tmp_path / "bad.zip"
        p.write_bytes(data)
        rep = backup.inspect(a.paths, a.market, p)
        assert not rep["ok"] and rep["errors"], name
        assert json.dumps(a.svc.snapshot(bid), sort_keys=True) == before, name
    assert [x.name for x in a.paths.tmp.iterdir()] == []


def test_t10_auto_backup_daily_and_rotation(env):
    env.load(wave(D0, 100))
    for i in range(5):                                # 模擬過去五天各有一份
        (env.paths.backups / f"auto-2024010{i}-000000.zip").write_bytes(b"old")
    p = backup.auto_backup(env.paths, env.market)
    assert p is not None and zipfile.ZipFile(p).testzip() is None
    autos = sorted(x.name for x in env.paths.backups.glob("auto-*.zip"))
    assert len(autos) == 3 and autos[-1] == p.name     # 成功後才輪替，保留最近三份
    assert backup.auto_backup(env.paths, env.market) is None   # 當日只備份一次
    assert storage.dir_usage(env.paths.root) < 5_000_000
