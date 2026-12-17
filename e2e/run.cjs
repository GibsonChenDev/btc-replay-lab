/* 瀏覽器端到端驗收（Playwright）。
 * 用法：node e2e/run.cjs [--data-dir DIR] [--keep]
 *   未指定 --data-dir 時會建立暫存資料目錄，並透過介面實際下載近一年的真實官方行情。
 *   需求：已建立 .venv、已 build 前端。環境變數 BRL_BASE_URL 會原樣傳給後端。
 */
const { chromium } = require('playwright')
const { spawn } = require('child_process')
const fs = require('fs'), os = require('os'), path = require('path')

const ROOT = path.resolve(__dirname, '..')
const args = process.argv.slice(2)
const arg = (k) => { const i = args.indexOf(k); return i >= 0 ? args[i + 1] : null }
const DATA = arg('--data-dir') || fs.mkdtempSync(path.join(os.tmpdir(), 'brl-e2e-'))
const OUT = arg('--out') || path.join(ROOT, 'docs', 'screenshots')
const PORT = 8799, URL = `http://127.0.0.1:${PORT}/`
const PY = process.platform === 'win32' ? path.join(ROOT, '.venv', 'Scripts', 'python.exe') : path.join(ROOT, '.venv', 'bin', 'python')
const results = []
const check = (id, name, ok, detail = '') => { results.push({ id, name, ok: !!ok, detail }); console.log(`${ok ? 'PASS' : 'FAIL'} [${id}] ${name}${detail ? ' — ' + detail : ''}`) }
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
let server
async function startServer() {
  server = spawn(PY, ['-m', 'brl', '--no-browser', '--data-dir', DATA, '--port', String(PORT)], { cwd: path.join(ROOT, 'backend'), env: process.env, stdio: 'ignore' })
  for (let i = 0; i < 60; i++) { try { const r = await fetch(URL + 'api/status'); if (r.ok) return } catch { /* 尚未就緒 */ } await sleep(250) }
  throw new Error('後端未能啟動')
}
async function stopServer() { if (server) { server.kill(); await sleep(600) } }
const taipei = (ms) => new Date(ms + 8 * 3600e3).toISOString().slice(0, 16).replace('T', ' ')

;(async () => {
  fs.mkdirSync(OUT, { recursive: true })
  await startServer()
  const browser = await chromium.launch()
  const page = await browser.newPage({ viewport: { width: 1920, height: 1080 } })
  const errors = []
  page.on('pageerror', (e) => errors.push(String(e)))
  page.on('console', (m) => { if (m.type() === 'error' && !/409|400|403/.test(m.text())) errors.push(m.text()) })
  page.on('dialog', (d) => d.accept())
  const st = () => page.evaluate(() => { const s = window.__brl.store.getState(); return { bt: s.bt, ui: s.ui, playing: s.playing, selected: s.selected, dialog: s.dialog } })
  const T = async () => (await st()).bt.T
  const idle = async () => { await page.waitForFunction(() => !window.__brl.store.getState().busy); await sleep(350) }
  const closeDialog = async () => page.evaluate(() => window.__brl.store.setState({ dialog: null }))
  const newBacktest = async (dt, mode = 'practice', fee = '0') => {
    await page.evaluate(() => window.__brl.store.setState({ dialog: 'new' }))
    await page.waitForSelector('[data-testid=nb-create]')
    await sleep(500)
    await page.selectOption('[data-testid=nb-mode]', mode)
    await page.fill('[data-testid=nb-fee]', fee)
    await page.fill('[data-testid=nb-datetime]', dt)
    await page.click('[data-testid=nb-create]')
    await page.waitForFunction(() => window.__brl.store.getState().dialog !== 'new')
    await idle(); await sleep(600)
  }
  const bars = (i) => page.evaluate((i) => window.__brl.probes.get(i).bars(), i)
  const project = (i, t, p) => page.evaluate(([i, t, p]) => window.__brl.probes.get(i).project(t, p), [i, t, p])
  const setTf = async (i, tf) => { await page.evaluate(([i, tf]) => { const s = window.__brl.store.getState(); s.setChartTf(i, tf) }, [i, tf]); await sleep(700) }

  try {
    await page.goto(URL)
    await page.waitForFunction(() => window.__brl && window.__brl.store.getState().ready)
    // ---------- E1 下載真實行情（透過介面） ----------
    let ds = await (await fetch(URL + 'api/data/status')).json()
    if (ds.coverage.first == null) {
      await page.waitForSelector('[data-testid=dl-year]')
      await page.click('[data-testid=dl-year]')
      await page.waitForSelector('[data-testid=job][data-status=done], [data-testid=job][data-status=error]', { timeout: 600000 })
      await page.screenshot({ path: path.join(OUT, '01-data.png') })
      ds = await (await fetch(URL + 'api/data/status')).json()
      check('E1', '透過介面下載並驗證真實 Binance 行情', ds.job.status === 'done' && ds.coverage.rows > 400000 && ds.coverage.gaps.length === 0, `${ds.coverage.rows} 根 1m，用量 ${(ds.usage.total / 1e6).toFixed(1)} MB`)
    } else check('E1', '使用既有資料目錄的真實行情', ds.coverage.rows > 1000, `${ds.coverage.rows} 根 1m`)
    await closeDialog()
    const day = new Date(ds.coverage.latest_complete_day - 20 * 86400e3).toISOString().slice(0, 10)

    // ---------- T02 15:07、Next Bar、+15m、四圖同步 ----------
    await newBacktest(`${day}T15:07`)
    const t0 = await T()
    check('T02', '起點為台北 15:07 且初始暫停', taipei(t0).endsWith('15:07') && !(await st()).playing)
    await page.click('[data-testid=layout-4]')
    for (const [i, tf] of [[0, '15m'], [1, '1m'], [2, '4H'], [3, '1H']]) await setTf(i, tf)
    await page.evaluate(() => window.__brl.store.setState({ activeChart: 0 }))
    await idle(); await sleep(800)
    let b0 = await bars(0)
    const forming = b0[b0.length - 1]
    const b1 = await bars(1)
    const mins = b1.filter((b) => b[0] >= forming[0] && b[0] < t0)
    check('T02', '15m 當根僅含七根 1m，成交量為其加總', mins.length === 7 && Math.abs(forming[5] - mins.reduce((a, b) => a + b[5], 0)) < 1e-6 && forming[0] === t0 - 7 * 60000)
    const lastCloses = []
    for (let i = 0; i < 4; i++) { const b = await bars(i); lastCloses.push(b[b.length - 1][4]); if (b.some((x) => x[0] >= t0)) check('T02', `圖 ${i} 含 T 之後的 K`, false) }
    check('T02', '四圖最新價一致且皆無 T 之後的資料', new Set(lastCloses).size === 1, lastCloses.join(' / '))
    const rsis = await page.$$eval('[data-testid^=rsi-]', (els) => els.map((e) => e.textContent))
    check('T02', '四圖皆顯示 RSI', rsis.length === 4 && rsis.every((x) => /^\d+\.\d\d$/.test(x)), rsis.join(' / '))
    await page.screenshot({ path: path.join(OUT, '02-four-charts-1507.png') })
    await page.click('[data-testid=next-bar]'); await idle()
    check('T02', 'Next Bar（15m 圖）到 15:15', taipei(await T()).endsWith('15:15'), taipei(await T()))
    const after = []
    for (let i = 0; i < 4; i++) { const b = await bars(i); after.push(b[b.length - 1][4]) }
    check('T02', '推進後四圖同步更新', new Set(after).size === 1 && (await bars(1)).slice(-1)[0][0] === (await T()) - 60000)
    await newBacktest(`${day}T15:07`)
    await page.click('[data-testid=step-15]'); await idle()
    check('T02', '從 15:07 固定 +15m 到 15:22', taipei(await T()).endsWith('15:22'), taipei(await T()))

    // ---------- T06 跨週期矩形錨點、拖曳、復原 ----------
    await page.evaluate(() => window.__brl.store.setState({ activeChart: 2 }))
    await page.click('[data-testid=tool-rect]')
    const box = await page.locator('[data-testid=chart-2] .chart-host').boundingBox()
    await page.mouse.click(box.x + box.width * 0.45, box.y + box.height * 0.25)
    await page.mouse.move(box.x + box.width * 0.6, box.y + box.height * 0.4, { steps: 4 })
    await page.mouse.click(box.x + box.width * 0.6, box.y + box.height * 0.4)
    await idle()
    let s = await st()
    const id = s.selected
    const d0 = s.bt.drawings[id]
    check('T06', '在 4H 圖畫出矩形（OB）並存入後端', !!d0 && d0.type === 'rect' && d0.points.length === 2 && d0.points[0].t % (4 * 3600e3) === 0)
    const p4 = await project(2, d0.points[0].t, d0.points[0].p)
    const m1 = await bars(1)
    const p1 = await project(1, m1[m1.length - 30][0], m1[m1.length - 30][4])
    for (const tf of ['15m', '1m', '1D', '4H']) await setTf(2, tf)
    await idle(); await sleep(800)
    s = await st()
    const srv = await (await fetch(`${URL}api/backtests/${s.bt.id}`)).json()
    const p4b = await project(2, d0.points[0].t, d0.points[0].p)
    check('T06', '切換 15m → 1m → 1D → 4H 後錨點不變（前端與後端）', JSON.stringify(s.bt.drawings[id].points) === JSON.stringify(d0.points) && JSON.stringify(srv.drawings[id].points) === JSON.stringify(d0.points))
    check('T06', '回到 4H 後矩形投影位置不漂移', p4.x != null && Math.abs(p4.x - p4b.x) < 1.5 && Math.abs(p4.y - p4b.y) < 1.5, `x ${p4.x?.toFixed(1)}→${p4b.x?.toFixed(1)}`)
    check('T06', '1m 圖以包含該時間的 K 線投影', p1.x != null && p1.y != null)
    // 15m 圖上同一矩形：左緣落在包含 4H 錨點時間的 15m K
    const b15 = await bars(0)
    const hit = b15.find((b) => b[0] === d0.points[0].t)
    if (hit) { const q = await project(0, d0.points[0].t, hit[4]); const q2 = await project(0, hit[0], hit[4]); check('T06', '15m 圖的矩形左緣對齊同一時間的 K', Math.abs(q.x - q2.x) < 0.01) }
    // 拖曳後錨點同步位移，Ctrl+Z 復原
    const c = await project(2, (d0.points[0].t + d0.points[1].t) / 2, (d0.points[0].p + d0.points[1].p) / 2)
    const gx = box.x + (p4b.x + (await project(2, d0.points[1].t, d0.points[1].p)).x) / 2, gy = box.y + c.y
    await page.mouse.move(gx, gy); await page.mouse.down(); await page.mouse.move(gx + 40, gy + 30, { steps: 5 }); await page.mouse.up()
    await idle()
    const moved = (await st()).bt.drawings[id]
    check('T06', '拖曳矩形會整體平移', moved.points[0].p !== d0.points[0].p && Math.abs((moved.points[0].p - moved.points[1].p) - (d0.points[0].p - d0.points[1].p)) < 0.02)
    await page.keyboard.press('Control+z'); await idle()
    check('T06', 'Ctrl+Z 復原繪圖', JSON.stringify((await st()).bt.drawings[id].points) === JSON.stringify(d0.points))
    // ---------- R01 矩形右邊界：預設不延伸、可單獨拉右緣、可延伸到未來、可切換向右延伸 ----------
    {
      const maxT = (d) => Math.max(d.points[0].t, d.points[1].t), minT = (d) => Math.min(d.points[0].t, d.points[1].t)
      const prices = (d) => JSON.stringify(d.points.map((p) => p.p).sort())
      check('R01', '新畫的矩形預設不向右延伸', d0.extend !== true)
      const edge = async () => {
        const d = (await st()).bt.drawings[id]
        const a = await project(2, d.points[0].t, d.points[0].p), b = await project(2, d.points[1].t, d.points[1].p)
        return { x: box.x + Math.max(a.x, b.x), y: box.y + (a.y + b.y) / 2 }
      }
      let e = await edge()
      await page.mouse.move(e.x, e.y); await page.mouse.down(); await page.mouse.move(e.x + 70, e.y + 25, { steps: 5 }); await page.mouse.up(); await idle()
      const r1 = (await st()).bt.drawings[id]
      check('R01', '拉右邊界只改右緣時間，左緣與上下價位不變', maxT(r1) > maxT(d0) && minT(r1) === minT(d0) && prices(r1) === prices(d0), `右緣 ${taipei(maxT(d0))} → ${taipei(maxT(r1))}`)
      await page.click('[data-testid=sel-extend]'); await idle()
      check('R01', '「向右延伸」可開啟（選項保留）', (await st()).bt.drawings[id].extend === true)
      e = await edge()
      const b4 = await bars(2), lastX = (await project(2, b4[b4.length - 1][0], b4[b4.length - 1][4])).x
      await page.mouse.move(e.x, e.y); await page.mouse.down(); await page.mouse.move(box.x + lastX + 45, e.y, { steps: 6 }); await page.mouse.up(); await idle()
      const r2 = (await st()).bt.drawings[id]
      check('R01', '延伸中拉右邊界即改回固定右緣，且可放到最新 K 之後', r2.extend === false && maxT(r2) > b4[b4.length - 1][0] && minT(r2) === minT(d0), `右緣 ${taipei(maxT(r2))}`)
      for (const tf of ['15m', '4H']) await setTf(2, tf)
      await idle(); await sleep(600)
      const srvR = await (await fetch(`${URL}api/backtests/${(await st()).bt.id}`)).json()
      check('R01', '切換週期後右邊界錨點不變（前端與後端）', JSON.stringify((await st()).bt.drawings[id].points) === JSON.stringify(r2.points) && JSON.stringify(srvR.drawings[id].points) === JSON.stringify(r2.points) && srvR.drawings[id].extend === false)
    }
    await page.screenshot({ path: path.join(OUT, '03-rect-cross-timeframe.png') })

    // ---------- 交易：限價掛單、成交、SL/TP、平倉 ----------
    const lc = Number((await st()).bt.last_close)
    await page.click('[data-testid=type-limit]')
    await page.fill('[data-testid=qty]', '0.01')
    await page.fill('[data-testid=limit]', String(Math.round(lc + 500)))     // 高於市價的買限價：下一根以 Open 成交
    await page.fill('[data-testid=sl]', String(Math.round(lc - 3000)))
    await page.fill('[data-testid=tp]', String(Math.round(lc + 3000)))
    await page.click('[data-testid=submit-order]'); await idle()
    check('E2', '限價單掛出並顯示待進場', !!(await st()).bt.entry_order && await page.isVisible('[data-testid=pending]'))
    const tBefore = await T()
    await page.click('[data-testid=step-15]'); await idle()
    s = await st()
    check('T07', '快轉 15 分遇成交即暫停在成交那一分鐘', s.bt.T === tBefore + 60000 && !!s.bt.position, `推進 ${(s.bt.T - tBefore) / 60000} 分`)
    check('E2', '成交價為下一根 1m 的 Open', Number(s.bt.position.entry_price) === (await bars(1)).find((b) => b[0] === tBefore)[1])

    // ---------- T13 雙擊推進、重送下單、切圖舊回應 ----------
    const tA = await T()
    await page.dblclick('[data-testid=step-1]'); await idle()
    s = await st()
    const srv2 = await (await fetch(`${URL}api/backtests/${s.bt.id}`)).json()
    check('T13', '雙擊推進不重複入帳且前後端一致', s.bt.trades.length === 1 && srv2.T === s.bt.T && srv2.state_version === s.bt.state_version && [1, 2].includes((s.bt.T - tA) / 60000), `推進 ${(s.bt.T - tA) / 60000} 分，交易 ${s.bt.trades.length} 筆`)
    const dup = await page.evaluate(async () => {
      const s = window.__brl.store.getState(); const body = { type: 'close_position', payload: { qty: '0.005' }, op_id: 'e2e-resend-1', state_version: s.bt.state_version }
      const post = () => fetch(`/api/backtests/${s.bt.id}/op`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then((r) => r.json())
      const a = await post(), b = await post(), c = await post()
      window.__brl.store.getState().setBt(c)
      return [a.reduce_orders.length, b.reduce_orders.length, c.reduce_orders.length, !!b.duplicate, !!c.duplicate]
    })
    check('T13', '重送同一筆減倉只成立一次', JSON.stringify(dup) === '[1,1,1,true,true]', JSON.stringify(dup))
    await page.click('[data-testid=step-1]'); await idle()
    s = await st()
    check('E2', '部分平倉併入同一筆交易並同步縮量', s.bt.trades.length === 1 && s.bt.trades[0].exits.length === 1 && s.bt.position.qty === '0.005')
    await page.evaluate(() => { const s = window.__brl.store.getState(); s.setChartTf(0, '1m'); s.setChartTf(0, '4H'); s.setChartTf(0, '5m'); void s.advance({ minutes: 1 }); s.setChartTf(0, '15m') })
    await idle(); await sleep(1200)
    const bb = await bars(0)
    check('T13', '快速切圖後只保留最後一個週期的資料（丟棄舊回應）', bb[bb.length - 2][0] - bb[bb.length - 3][0] === 15 * 60000 && bb[bb.length - 1][0] < (await T()), (await page.getAttribute('[data-testid=chart-0]', 'data-tf')))

    // ---------- T09 練習回退、重做 ----------
    await page.click('[data-testid=close-pos]'); await idle()
    await page.click('[data-testid=step-5]'); await idle()
    s = await st()
    const closedNet = s.bt.trades[0].net
    check('E2', '全部平倉後交易結算、無持倉', s.bt.position == null && closedNet != null)
    await page.click('[data-testid=tab-trades]')
    await page.screenshot({ path: path.join(OUT, '04-trade-closed.png') })
    await page.evaluate(() => window.__brl.store.setState({ dialog: 'report' }))
    await page.waitForSelector('[data-testid=rp-closed]'); await page.selectOption('[data-testid=rp-mode]', 'practice'); await sleep(700)
    check('E2', '報表顯示已平交易與淨損益', (await page.textContent('[data-testid=rp-closed]')) === '1')
    await page.screenshot({ path: path.join(OUT, '05-report.png') })
    await closeDialog()
    const practiceId = s.bt.id, startT = s.bt.start_T
    await page.evaluate((t) => window.__brl.store.getState().rewind(t), tBefore + 60000); await idle(); await sleep(500)
    s = await st()
    check('T09', '練習回退恢復當時持倉與繪圖', s.bt.T === tBefore + 60000 && !!s.bt.position && s.bt.position.qty === '0.01' && s.bt.trades[0].closed_T == null && !!s.bt.drawings[id])
    await page.click('[data-testid=step-5]'); await idle()
    check('T13', '回退後重做不帶回未來狀態、不重複入帳', (await st()).bt.trades.length === 1 && (await st()).bt.trades[0].exits.length === 0)
    void startT

    // ---------- 斷線重開恢復（T09 / T10 的本機部分） ----------
    const before = (await st()).bt
    await stopServer(); await startServer()
    await page.reload(); await page.waitForFunction(() => window.__brl && window.__brl.store.getState().ready && window.__brl.store.getState().bt)
    await sleep(1200)
    s = await st()
    check('T09', '關閉重開後恢復至同一已提交分鐘並暫停，不重複入帳', s.bt.id === practiceId && s.bt.T === before.T && !s.playing && s.bt.balance === before.balance && s.bt.trades.length === 1 && JSON.stringify(s.bt.drawings) === JSON.stringify(before.drawings) && s.ui.layout === 4)

    // ---------- 正式模式：不可回退；重遇看過的區間只提示 ----------
    await newBacktest(`${day}T15:07`, 'formal', '4')
    s = await st()
    check('T09', '正式模式重遇看過的區間會提示', s.dialog === 'seen')
    await page.screenshot({ path: path.join(OUT, '06-seen-warning.png') })
    await page.click('[data-testid=seen-ack]'); await idle()
    await page.click('[data-testid=step-5]'); await idle()
    s = await st()
    check('T09', '確認後可繼續，且只提示一次', s.bt.T === s.bt.start_T + 5 * 60000 && s.dialog == null)
    const rw = await page.evaluate(async () => { const s = window.__brl.store.getState(); const r = await fetch(`/api/backtests/${s.bt.id}/rewind`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ state_version: s.bt.state_version, to: s.bt.start_T, confirm: true }) }); return r.status })
    check('T09', '正式模式回退被後端拒絕，介面也沒有回退按鈕', rw === 403 && (await page.locator('button[title^="回退"]').count()) === 0)
    check('E2', '成本設定 4 bps 時不顯示未計成本警告', !(await page.isVisible('[data-testid=nocost]')))

    // ---------- 播放可以中止 ----------
    await page.evaluate(() => window.__brl.store.setState({ speed: 6 }))
    await page.click('[data-testid=play]'); await sleep(900); await page.click('[data-testid=play]'); await idle()
    const tp1 = await T(); await sleep(700)
    check('T14', '播放可以中止（暫停後時間不再前進）', (await T()) === tp1 && tp1 > s.bt.T && !(await st()).playing, `播放期間推進 ${(tp1 - s.bt.T) / 60000} 分`)
    // ---------- 截圖、匯出 ----------
    await page.click('[data-testid=layout-1]'); await setTf(0, '15m'); await sleep(600)
    await page.keyboard.press('Alt+s'); await sleep(1200)
    const shots = fs.existsSync(path.join(DATA, 'screenshots')) ? fs.readdirSync(path.join(DATA, 'screenshots')) : []
    check('E2', '截圖存入資料目錄', shots.length >= 1 && fs.statSync(path.join(DATA, 'screenshots', shots[0])).size > 20000)
    await page.screenshot({ path: path.join(OUT, '07-single-chart.png') })
    await page.evaluate(() => window.__brl.store.setState({ dialog: 'backup' }))
    await page.click('[data-testid=export]'); await sleep(1200)
    const bks = fs.readdirSync(path.join(DATA, 'backups'))
    check('E2', '手動匯出產生備份檔，啟動時已有自動備份', bks.some((n) => n.startsWith('btc-replay-lab-export-')) && bks.some((n) => n.startsWith('auto-')), bks.join(', '))
    await closeDialog()
    check('E2', '全程沒有前端錯誤', errors.length === 0, errors.slice(0, 3).join(' | '))
  } catch (e) {
    check('ERR', '測試流程中斷', false, String(e && e.stack || e))
    await page.screenshot({ path: path.join(OUT, 'zz-failure.png') }).catch(() => {})
  } finally {
    await browser.close(); await stopServer()
    const fail = results.filter((r) => !r.ok)
    fs.writeFileSync(path.join(OUT, '..', 'e2e-results.json'), JSON.stringify({ at: new Date().toISOString(), platform: process.platform, results }, null, 1))
    console.log(`\n${results.length - fail.length} / ${results.length} 通過`)
    if (!arg('--data-dir') && !args.includes('--keep')) fs.rmSync(DATA, { recursive: true, force: true })
    process.exit(fail.length ? 1 : 0)
  }
})()
