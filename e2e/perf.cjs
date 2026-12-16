/* T14 瀏覽器端效能量測：四圖首次載入、逐步推進、跳播一天、JS 記憶體。
 * 用法：node e2e/perf.cjs --data-dir <已下載行情的資料目錄> [--out docs/perf-browser.json]
 */
const { chromium } = require('playwright')
const { spawn } = require('child_process')
const fs = require('fs'), os = require('os'), path = require('path')
const ROOT = path.resolve(__dirname, '..')
const args = process.argv.slice(2)
const arg = (k) => { const i = args.indexOf(k); return i >= 0 ? args[i + 1] : null }
const DATA = arg('--data-dir'); if (!DATA) { console.error('需要 --data-dir'); process.exit(2) }
const PORT = 8798, URL = `http://127.0.0.1:${PORT}/`
const PY = process.platform === 'win32' ? path.join(ROOT, '.venv', 'Scripts', 'python.exe') : path.join(ROOT, '.venv', 'bin', 'python')
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
;(async () => {
  const server = spawn(PY, ['-m', 'brl', '--no-browser', '--data-dir', DATA, '--port', String(PORT)], { cwd: path.join(ROOT, 'backend'), stdio: 'ignore' })
  for (let i = 0; i < 80; i++) { try { if ((await fetch(URL + 'api/status')).ok) break } catch { /* wait */ } await sleep(250) }
  const browser = await chromium.launch()
  const page = await browser.newPage({ viewport: { width: 1920, height: 1080 } })
  page.on('dialog', (d) => d.accept())
  const out = { platform: `${os.platform()} ${os.release()}`, cpus: os.cpus().length, cpu: os.cpus()[0]?.model, mem_gb: Math.round(os.totalmem() / 2 ** 30), viewport: '1920x1080', headless: true, measured_at: new Date().toISOString() }
  try {
    const ds = await (await fetch(URL + 'api/data/status')).json()
    out.data = { rows_1m: ds.coverage.rows, first: new Date(ds.coverage.first).toISOString(), last: new Date(ds.coverage.last).toISOString(), disk_total_bytes: ds.usage.total }
    const acc = (await (await fetch(URL + 'api/accounts')).json())[0].id
    const ver = (await (await fetch(URL + 'api/strategies')).json())[0].versions[0].id
    const day = new Date(ds.coverage.latest_complete_day - 30 * 86400e3).toISOString().slice(0, 10)
    const bt = await (await fetch(URL + 'api/backtests', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ mode: 'practice', account_id: acc, strategy_version_id: ver, initial: '100000', name: 'T14 瀏覽器量測', select: { kind: 'datetime', datetime: `${day}T15:07` } }) })).json()
    await fetch(URL + 'api/settings/last_backtest', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ value: bt.id }) })
    await fetch(URL + 'api/settings/ui', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ value: { layout: 4, charts: [{ tf: '15m' }, { tf: '1m' }, { tf: '4H' }, { tf: '1H' }] } }) })
    const loaded = () => page.waitForFunction(() => { const b = window.__brl; if (!b || b.probes.size < 4) return false; for (const p of b.probes.values()) if (p.bars().length < 250) return false; return true }, null, { timeout: 60000 })
    // 四圖首次載入（含頁面載入）
    const firsts = []
    for (let i = 0; i < 3; i++) { const t = Date.now(); await page.goto(URL); await loaded(); firsts.push(Date.now() - t); await sleep(500) }
    out.four_chart_first_load_ms = { cold: firsts[0], warm: firsts.slice(1) }
    const lastT = (i) => page.evaluate((i) => { const b = window.__brl.probes.get(i).bars(); return b[b.length - 1][0] }, i)
    const T = () => page.evaluate(() => window.__brl.store.getState().bt.T)
    // 逐步推進：點 +1m 到四圖皆更新
    const steps = []
    for (let i = 0; i < 40; i++) {
      const t0 = await T(); const t = Date.now()
      await page.click('[data-testid=step-1]')
      await page.waitForFunction((t0) => { const b = window.__brl; if (b.store.getState().bt.T <= t0) return false; const m = b.probes.get(1).bars(); return m[m.length - 1][0] === b.store.getState().bt.T - 60000 }, t0)
      steps.push(Date.now() - t)
    }
    steps.sort((a, b) => a - b)
    out.step_advance_ms = { n: steps.length, median: steps[steps.length >> 1], p95: steps[Math.floor(steps.length * 0.95)], max: steps[steps.length - 1] }
    // 跳播一天
    const jumps = []
    for (let i = 0; i < 3; i++) {
      const t0 = await T(); const t = Date.now()
      await page.evaluate(() => { void window.__brl.store.getState().jump(1440) })
      await page.waitForFunction((t0) => { const b = window.__brl; const s = b.store.getState(); if (s.bt.T !== t0 + 1440 * 60000 || s.playing) return false; const m = b.probes.get(1).bars(); return m[m.length - 1][0] === s.bt.T - 60000 }, t0, { timeout: 60000 })
      jumps.push(Date.now() - t)
    }
    out.jump_one_day_ms = jumps
    // 播放 5 秒後中止
    await page.evaluate(() => window.__brl.store.setState({ speed: 5 }))
    const tp = await T(); await page.click('[data-testid=play]'); await sleep(5000); await page.click('[data-testid=play]'); await sleep(500)
    const tq = await T(); await sleep(800)
    out.play_60x = { minutes_in_5s: (tq - tp) / 60000, stopped: (await T()) === tq }
    out.js_heap_mb = await page.evaluate(() => (performance.memory ? Math.round(performance.memory.usedJSHeapSize / 1048576) : null))
    void lastT
    await page.screenshot({ path: path.join(ROOT, 'docs', 'screenshots', '08-full-history-four-charts.png') })
    await fetch(URL + 'api/backtests/' + bt.id, { method: 'DELETE' })
  } finally {
    await browser.close(); server.kill()
    const txt = JSON.stringify(out, null, 1); console.log(txt)
    if (arg('--out')) fs.writeFileSync(arg('--out'), txt)
  }
})()
