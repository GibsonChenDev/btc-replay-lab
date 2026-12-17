import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { createChart, LineSeries } from 'lightweight-charts'
import type { UTCTimestamp } from 'lightweight-charts'
import { api, fmtN, fmtT, MIN, TPE, validTf } from '../api'
import { useApp } from '../store'
import { Icon } from './Icons'

const close = () => useApp.setState({ dialog: null })
export function Modal({ title, children, wide, onClose }: { title: string; children: ReactNode; wide?: boolean; onClose?: () => void }) {
  return (
    <div className="modal-bg" onMouseDown={(e) => { if (e.target === e.currentTarget) (onClose || close)() }}>
      <div className={`modal ${wide ? 'wide' : ''}`} role="dialog" aria-label={title}>
        <div className="modal-h"><b>{title}</b><button className="ico" aria-label="關閉" onClick={onClose || close}><Icon name="close" /></button></div>
        <div className="modal-b">{children}</div>
      </div>
    </div>
  )
}
const GB = (n: number) => (n / 1e9).toFixed(3) + ' GB'
const dayStr = (ms: number | null | undefined) => (ms == null ? '—' : new Date(ms).toISOString().slice(0, 10))
const tpeDate = (ms: number) => new Date(ms + TPE).toISOString().slice(0, 10)

// ---------------------------------------------------------------- 資料管理
export function DataDialog() {
  const [d, setD] = useState<any>(null)
  const [month, setMonth] = useState('')
  const [checking, setChecking] = useState(false)
  const toast = useApp.getState().toast
  const load = () => api.dataStatus().then(setD).catch((e) => toast('err', e.message))
  useEffect(() => { void load(); const t = setInterval(load, 1500); return () => clearInterval(t) }, [])
  if (!d) return <Modal title="行情資料"><div className="dim">載入中…</div></Modal>
  const cov = d.coverage, job = d.job, run = job.status === 'running'
  const start = (b: any) => api.download(b).then(load).catch((e) => toast('err', e.message))
  const used = d.usage.total / d.usage.limit
  return (
    <Modal title="行情資料（Binance USDⓈ-M BTCUSDT 永續 · 成交價 1m）" wide>
      <div className="cards">
        <div><span>實際覆蓋範圍（UTC）</span><b data-testid="cov-range">{cov.first == null ? '尚無資料' : `${dayStr(cov.first)} ～ ${dayStr(cov.last - 1)}`}</b></div>
        <div><span>最新完整日（UTC）</span><b data-testid="cov-latest">{dayStr(cov.latest_complete_day)}</b></div>
        <div><span>1m 根數</span><b data-testid="cov-rows">{cov.rows.toLocaleString()}</b></div>
        <div><span>官方最早 / 最新已發布</span><b>{d.meta.earliest_published || '未知'} ／ {d.meta.latest_published || '未知'}</b></div>
      </div>
      <div className="usage"><div style={{ width: `${Math.min(100, used * 100)}%` }} className={used > 0.9 ? 'hot' : ''} /></div>
      <div className="dim small">資料目錄用量 {GB(d.usage.total)} / 上限 {GB(d.usage.limit)}（行情 {GB(d.usage.market)}、使用者資料 {GB(d.usage.user)}、備份 {GB(d.usage.backups)}、截圖 {GB(d.usage.screenshots)}、暫存 {GB(d.usage.tmp)}、日誌 {GB(d.usage.logs)}）
        <button className="link" disabled={run} onClick={() => api.cleanup().then((r) => { toast('ok', `已清除暫存 ${r.freed.toLocaleString()} bytes`); void load() }).catch((e) => toast('err', e.message))}>清除暫存</button></div>
      <h4>下載 / 更新 / 修復 <small className="dim">只有按下按鈕才會連網</small></h4>
      <div className="btns">
        <button className="primary" data-testid="dl-year" disabled={run} onClick={() => start({ scope: 'year' })}>下載歷史資料（近一年）</button>
        <button data-testid="dl-all" disabled={run} onClick={() => start({ scope: 'all' })}>下載全部歷史</button>
        <button data-testid="dl-update" disabled={run || cov.first == null} onClick={() => start({ scope: 'update' })}>更新到最新</button>
        <button data-testid="dl-repair" disabled={run || cov.first == null} onClick={() => start({ scope: 'update', repair: true })}>修復缺漏</button>
        {run && <button onClick={() => api.cancelDownload()}>取消</button>}
      </div>
      {job.status !== 'idle' && (
        <div className={`banner ${job.status === 'error' ? 'err' : ''}`} data-testid="job" data-status={job.status}>
          狀態：{({ running: '進行中', done: '完成', error: '已安全停止（錯誤）', cancelled: '已取消' } as any)[job.status]}
          　進度 {job.done ?? 0} / {job.total ?? 0}{job.current ? `　目前：${job.current}` : ''}
          {(job.errors || []).map((e: string, i: number) => <div key={i}>✗ {e}</div>)}
        </div>
      )}
      {d.conflicts.length > 0 && (
        <div className="banner err">
          <b>官方資料與現存列不同（已隔離，尚未寫入）</b>
          {d.conflicts.map((c: any) => (
            <div key={c.id}>{c.key}：{c.rows} 列，日期 {c.days.slice(0, 6).join('、')}{c.days.length > 6 ? '…' : ''}；受影響回測 {c.affected_backtests.length ? c.affected_backtests.map((b: any) => b.name).join('、') : '無'}<div className="dim small">{c.sample}</div></div>
          ))}
          <button disabled={run} onClick={() => { if (window.confirm('確認以官方資料原子替換上述日期？受影響的舊回測將保留原報告但禁止直接續播。')) void start({ scope: 'update', repair: true, confirm_replace: true }) }}>確認修復並替換</button>
        </div>
      )}
      <h4>缺口與連續可回放區間</h4>
      <div className="scroll small">
        {cov.ranges.map((r: number[], i: number) => <div key={i}>✓ 連續完整：{dayStr(r[0])} ～ {dayStr(r[1] - 1)}（UTC）</div>)}
        {cov.incomplete_days.map((x: any) => <div key={x.day} className="warn">⚠ 不完整日 {dayStr(x.day)}：{x.rows} / 1440 根{x.day === cov.first - (cov.first % 86400000) ? '（首日非全天，保留實際資料）' : ''}</div>)}
        {cov.gaps.slice(0, 50).map((g: any, i: number) => <div key={i} className="warn">✗ 缺口：{fmtT(g.from)} ～ {fmtT(g.to)}（台北）{g.kind === 'missing_days' ? '整日缺檔' : '缺分鐘'}</div>)}
        {cov.first != null && !cov.gaps.length && <div className="dim">覆蓋範圍內沒有缺口。</div>}
        <div className="dim">每日檔未發布不等於該日無交易；缺口不會以前值或插值填補，回放會停在缺口前。</div>
      </div>
      <h4>抽驗高週期聚合（對照官方 15m、4H、1D、1W、1M）</h4>
      <div className="btns">
        <input placeholder="YYYY-MM" value={month} onChange={(e) => setMonth(e.target.value)} data-testid="verify-month" />
        <button disabled={run || checking} data-testid="verify-go" onClick={() => { setChecking(true); api.verifyTf(month).then(() => load()).catch((e) => toast('err', e.message)).finally(() => setChecking(false)) }}>{checking ? '抽驗中…' : '連網抽驗'}</button>
      </div>
      {d.tf_checks.length > 0 && <table className="small"><thead><tr><th>週期</th><th>月份</th><th>官方根數</th><th>已比對</th><th>差異</th><th>說明</th></tr></thead><tbody>
        {d.tf_checks.map((c: any, i: number) => <tr key={i}><td>{c.tf}</td><td>{c.period}</td><td>{c.bars}</td><td>{c.compared}</td><td className={c.mismatches ? 'down' : 'up'}>{c.mismatches < 0 ? '無法抽驗' : c.mismatches}</td><td>{c.detail}</td></tr>)}
      </tbody></table>}
      <div className="dim small">首版不下載 AggTrades、逐筆成交、訂單簿、Mark Price、Index Price、Funding Rate。</div>
    </Modal>
  )
}

// ---------------------------------------------------------------- 新回測
export function NewBacktestDialog() {
  const s = useApp.getState()
  const [accounts, setAccounts] = useState<any[]>([])
  const [strats, setStrats] = useState<any[]>([])
  const [cov, setCov] = useState<any>(null)
  const [f, setF] = useState<any>({
    account_id: '', strategy_version_id: '', mode: 'practice', initial: '10000', fee_bps: '0', slip_bps: '0', leverage: localStorage.getItem('brl.leverage') || '100',
    kind: 'datetime', datetime: '', from: '', to: '', time: '08:00', by: 'time', session_id: 'newyork', before_min: '30',
    include_weekends: true, days: '',
  })
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    void Promise.all([api.accounts(), api.strategies(), api.dataStatus()]).then(([a, st, ds]) => {
      setAccounts(a); setStrats(st); setCov(ds.coverage)
      const c = ds.coverage
      const lastDay = c.latest_complete_day
      setF((x: any) => ({
        ...x, account_id: a[0]?.id || '', strategy_version_id: st[0]?.versions.at(-1)?.id || '',
        datetime: lastDay != null ? `${tpeDate(lastDay - 7 * 86400000)}T08:00` : '',
        from: c.first != null ? tpeDate(Math.max(c.first + 86400000, (lastDay ?? c.first) - 180 * 86400000)) : '', to: lastDay != null ? tpeDate(lastDay - 86400000) : '',
      }))
    })
  }, [])
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.type === 'checkbox' ? e.target.checked : e.target.value })
  const submit = async () => {
    setBusy(true)
    try {
      const select = f.kind === 'datetime' ? { kind: 'datetime', datetime: f.datetime }
        : { kind: 'random', from: f.from, to: f.to, include_weekends: f.include_weekends, ...(f.by === 'time' ? { time: f.time } : { session_id: f.session_id, before_min: Number(f.before_min) || 0 }) }
      const bt = await api.createBacktest({ mode: f.mode, account_id: f.account_id, strategy_version_id: f.strategy_version_id, initial: f.initial, fee_bps: f.fee_bps, slip_bps: f.slip_bps, leverage: f.leverage, select, days: f.days ? Number(f.days) : null })
      const v = bt.validation
      await s.openBacktest(bt.id)
      close()
      s.toast('ok', `已建立回測，起點 ${fmtT(bt.T)}（台北）。連續可回放至 ${fmtT(v.contiguous_until)}。`)
      if (!v.end_covered) s.toast('warn', '指定終點之前存在行情缺口，回放會停在缺口前。')
      if (bt.mode === 'formal' && bt.seen_overlaps?.some((o) => o.from <= bt.T && o.to > bt.T)) useApp.setState({ dialog: 'seen' })
    } catch (e) { s.toast('err', (e as Error).message) } finally { setBusy(false) }
  }
  const sessions = (useApp.getState().settings.sessions || []) as any[]
  return (
    <Modal title="建立新回測">
      {cov && cov.first == null && <div className="banner err">尚未下載行情。請先到「資料」下載歷史資料。</div>}
      <div className="form">
        <label>帳戶<span className="inl"><select value={f.account_id} onChange={set('account_id')}>{accounts.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select>
          <button onClick={async () => { const n = window.prompt('新模擬帳戶名稱'); if (n) { const a = await api.createAccount(n); setAccounts([...accounts, a]); setF({ ...f, account_id: a.id }) } }}>＋</button></span></label>
        <label>策略版本<select value={f.strategy_version_id} onChange={set('strategy_version_id')}>
          {strats.flatMap((st) => st.versions.map((v: any) => <option key={v.id} value={v.id}>{st.name} v{v.version}</option>))}</select></label>
        <label>模式<select value={f.mode} onChange={set('mode')} data-testid="nb-mode"><option value="practice">練習（可回退重做）</option><option value="formal">正式（不可回退、不可改寫成交）</option></select></label>
        <label>起始資金（USDT）<input value={f.initial} onChange={set('initial')} data-testid="nb-initial" /></label>
        <label>費率（bps，每次成交）<input value={f.fee_bps} onChange={set('fee_bps')} data-testid="nb-fee" /></label>
        <label>滑價（bps，市價與停損）<input value={f.slip_bps} onChange={set('slip_bps')} /></label>
        <label>槓桿（1–100 倍，建立後固定）<input value={f.leverage} data-testid="nb-leverage" inputMode="numeric" onChange={(e) => { const v = e.target.value.replace(/\D/g, ''); localStorage.setItem('brl.leverage', v || '1'); setF({ ...f, leverage: v }) }} /></label>
      </div>
      {Number(f.fee_bps) === 0 && Number(f.slip_bps) === 0 && <div className="banner warn">⚠ 費率與滑價為 0：未計成本。參考：Binance 永續 taker 約 4–5 bps。費率與滑價在建立後固定。</div>}
      {Number(f.leverage) > 1 && <div className="banner warn">⚠ 全倉模式：保證金 = 名目 ÷ 槓桿，整個帳戶餘額都是保證金。權益降到維持保證金（名目 × 0.4%）即強制平倉，餘額歸零、此回測結束。</div>}
      <h4>選日（顯示與輸入皆為台北時間，保留真實日期）</h4>
      <div className="seg">
        <button className={f.kind === 'datetime' ? 'on' : ''} onClick={() => setF({ ...f, kind: 'datetime' })}>指定日期時間</button>
        <button className={f.kind === 'random' ? 'on' : ''} data-testid="nb-random" onClick={() => setF({ ...f, kind: 'random' })}>範圍內隨機日期</button>
      </div>
      {f.kind === 'datetime' ? (
        <div className="form"><label>起點<input type="datetime-local" value={f.datetime} onChange={set('datetime')} data-testid="nb-datetime" /></label></div>
      ) : (
        <div className="form">
          <label>日期範圍起<input type="date" value={f.from} onChange={set('from')} /></label>
          <label>日期範圍迄<input type="date" value={f.to} onChange={set('to')} /></label>
          <label>起點時間<select value={f.by} onChange={set('by')}><option value="time">固定時間</option><option value="session">相對交易時段</option></select></label>
          {f.by === 'time' ? <label>固定時間（台北）<input type="time" value={f.time} onChange={set('time')} /></label> : (<>
            <label>交易時段<select value={f.session_id} onChange={set('session_id')}>{sessions.map((x) => <option key={x.id} value={x.id}>{x.name}（{x.tz} {x.start}）</option>)}</select></label>
            <label>提前 N 分鐘<input value={f.before_min} onChange={set('before_min')} /></label>
          </>)}
          <label className="chk"><input type="checkbox" checked={f.include_weekends} onChange={set('include_weekends')} />包含週末</label>
        </div>
      )}
      <div className="form"><label>連續多日（選填，天數；留空則無終點）<input value={f.days} onChange={set('days')} placeholder="例如 5" /></label></div>
      <div className="dim small">正式模式重遇看過的區間只會提示一次，仍可繼續。每次新回測取得獨立資金快照。</div>
      <div className="btns end"><button onClick={close}>取消</button><button className="primary" data-testid="nb-create" disabled={busy || !f.account_id} onClick={submit}>建立並開始（初始暫停）</button></div>
    </Modal>
  )
}

export function BacktestsDialog() {
  const [list, setList] = useState<any[]>([])
  const s = useApp.getState()
  const load = () => api.backtests().then(setList)
  useEffect(() => { void load() }, [])
  return (
    <Modal title="回測清單" wide>
      <table><thead><tr><th>名稱</th><th>模式</th><th>帳戶</th><th>策略</th><th>起點</th><th>目前</th><th>餘額</th><th>已平</th><th /></tr></thead><tbody>
        {list.map((b) => <tr key={b.id}>
          <td>{b.name}</td><td><span className={`mode ${b.mode}`}>{b.mode === 'formal' ? '正式' : '練習'}</span></td><td>{b.account_name}</td><td>{b.strategy}</td>
          <td>{fmtT(b.start_T)}</td><td>{fmtT(b.T)}</td><td>{fmtN(b.balance)}</td><td>{b.closed_trades}{b.open_position ? '（持倉中）' : ''}</td>
          <td><button className="link" onClick={async () => { await s.openBacktest(b.id); close() }}>開啟</button>
            {b.mode === 'practice' && <button className="link" onClick={async () => { if (window.confirm(`刪除練習回測「${b.name}」？`)) { if (useApp.getState().bt?.id === b.id) await s.openBacktest(null); await api.deleteBacktest(b.id); void load() } }}>刪除</button>}</td>
        </tr>)}
        {!list.length && <tr><td colSpan={9} className="dim">尚無回測</td></tr>}
      </tbody></table>
      <div className="dim small">正式回測不可刪除或回退；單機工具不承諾防止自行篡改資料庫。</div>
    </Modal>
  )
}

// ---------------------------------------------------------------- 策略
export function StrategiesDialog() {
  const [list, setList] = useState<any[]>([])
  const [e, setE] = useState<any>(null)
  const toast = useApp.getState().toast
  const load = () => api.strategies().then(setList)
  useEffect(() => { void load() }, [])
  const edit = (st: any, v: any) => setE({ strategy_id: st?.id, version_id: v?.id, name: st?.name || '', description: v?.description || '', checklist: (v?.checklist || []).join('\n'), conditions: v?.conditions || '', tags: (v?.tags || []).join(', '), used: v?.used })
  const save = async () => {
    try {
      const r = await api.saveStrategy({ ...e, checklist: e.checklist.split('\n').map((x: string) => x.trim()).filter(Boolean), tags: e.tags.split(',').map((x: string) => x.trim()).filter(Boolean) })
      toast('ok', r.new_version ? `已另建新版本 v${r.version ?? 1}（舊版本與歷史績效不變）` : '已儲存')
      setE(null); void load()
    } catch (err) { toast('err', (err as Error).message) }
  }
  return (
    <Modal title="策略與版本" wide>
      {!e ? (<>
        <div className="btns"><button className="primary" onClick={() => edit(null, null)}>＋ 新策略</button></div>
        {list.map((st) => (
          <div key={st.id} className="sec"><h4>{st.name}</h4>
            <table><thead><tr><th>版本</th><th>描述</th><th>Checklist</th><th>標籤</th><th>狀態</th><th /></tr></thead><tbody>
              {st.versions.map((v: any) => <tr key={v.id}><td>v{v.version}</td><td>{v.description}</td><td>{v.checklist.length} 項</td><td>{v.tags.join('、')}</td><td>{v.used ? '已被回測使用（不可改）' : '未使用'}</td>
                <td><button className="link" onClick={() => edit(st, v)}>{v.used ? '以此另建新版本' : '編輯'}</button></td></tr>)}
            </tbody></table></div>
        ))}
        <div className="dim small">僅供人工 Checklist 與紀錄用途；程式不會產生自動訊號、策略判斷或下單。</div>
      </>) : (<>
        {e.used && <div className="banner warn">此版本已被回測使用：儲存時會另建新版本，歷史交易保留原版本快照。</div>}
        <div className="form one">
          <label>策略名稱<input value={e.name} onChange={(x) => setE({ ...e, name: x.target.value })} /></label>
          <label>描述<textarea rows={2} value={e.description} onChange={(x) => setE({ ...e, description: x.target.value })} /></label>
          <label>人工 Checklist（每行一項）<textarea rows={5} value={e.checklist} onChange={(x) => setE({ ...e, checklist: x.target.value })} placeholder={'4H 已標註 OB\n15m 出現 CHoCH\n1m 回踩進場'} /></label>
          <label>條件 / 規則說明<textarea rows={3} value={e.conditions} onChange={(x) => setE({ ...e, conditions: x.target.value })} /></label>
          <label>標籤（逗號分隔）<input value={e.tags} onChange={(x) => setE({ ...e, tags: x.target.value })} /></label>
        </div>
        <div className="btns end"><button onClick={() => setE(null)}>返回</button><button className="primary" onClick={save}>儲存</button></div>
      </>)}
    </Modal>
  )
}

// ---------------------------------------------------------------- 報表
function Curve({ pts, initial }: { pts: any[]; initial: string }) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!ref.current) return
    const ch = createChart(ref.current, { autoSize: true, layout: { background: { color: '#131722' }, textColor: '#9ca3af', fontSize: 10 }, grid: { vertLines: { visible: false }, horzLines: { color: '#1c2030' } }, timeScale: { tickMarkFormatter: (t: number) => `#${t}`, borderColor: '#2a2e39' }, rightPriceScale: { borderColor: '#2a2e39' }, handleScroll: false, handleScale: false, localization: { timeFormatter: (t: number) => (t === 0 ? '起始資金' : `第 ${t} 筆已平交易後`) } })
    const sr = ch.addSeries(LineSeries, { color: '#2962ff', lineWidth: 2, priceLineVisible: false })
    sr.setData(pts.map((p, i) => ({ time: i as UTCTimestamp, value: Number(p.balance) })))
    sr.createPriceLine({ price: Number(initial), color: '#6b7280', lineStyle: 2, lineWidth: 1, axisLabelVisible: false, title: '起始' })
    ch.timeScale().fitContent()
    return () => ch.remove()
  }, [pts, initial])
  return <div className="curve" ref={ref} />
}
const pct = (x: number | null | undefined) => (x == null ? 'N/A' : (x * 100).toFixed(2) + '%')
export function ReportDialog() {
  const [accounts, setAccounts] = useState<any[]>([])
  const [strats, setStrats] = useState<any[]>([])
  const [f, setF] = useState<any>({ mode: useApp.getState().bt?.mode || 'formal', account_id: '', strategy_id: '', strategy_version_id: '', from: '', to: '', group_by: 'strategy_version_id' })
  const [r, setR] = useState<any>(null)
  useEffect(() => { void api.accounts().then(setAccounts); void api.strategies().then(setStrats) }, [])
  useEffect(() => {
    const toMs = (d: string, end: boolean) => (d ? Date.parse(d + 'T00:00:00Z') - TPE + (end ? 86400000 : 0) : null)
    void api.report({ ...f, start: toMs(f.from, false), end: toMs(f.to, true), from: undefined, to: undefined }).then(setR).catch((e) => useApp.getState().toast('err', e.message))
  }, [f])
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value })
  const sm = r?.summary
  const Metrics = ({ m }: { m: any }) => (<>
    <td>{m.closed_trades}</td><td>{pct(m.win_rate)}</td><td className={Number(m.net_pnl) >= 0 ? 'up' : 'down'}>{fmtN(m.net_pnl)}</td>
    <td>{m.avg_r == null ? 'N/A' : m.avg_r.toFixed(2)}（{m.r_samples}）</td><td>{m.profit_factor == null ? 'N/A' : m.profit_factor.toFixed(2)}</td><td>{pct(m.max_drawdown)}</td>
  </>)
  return (
    <Modal title="績效報表" wide>
      <div className="form filters">
        <label>模式<select value={f.mode} onChange={set('mode')} data-testid="rp-mode"><option value="formal">正式</option><option value="practice">練習</option></select></label>
        <label>帳戶<select value={f.account_id} onChange={set('account_id')}><option value="">全部</option>{accounts.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select></label>
        <label>策略<select value={f.strategy_id} onChange={(e) => setF({ ...f, strategy_id: e.target.value, strategy_version_id: '' })}><option value="">全部</option>{strats.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select></label>
        <label>版本<select value={f.strategy_version_id} onChange={set('strategy_version_id')}><option value="">全部</option>{strats.filter((x) => !f.strategy_id || x.id === f.strategy_id).flatMap((st) => st.versions.map((v: any) => <option key={v.id} value={v.id}>{st.name} v{v.version}</option>))}</select></label>
        <label>平倉日起（台北）<input type="date" value={f.from} onChange={set('from')} /></label>
        <label>平倉日迄<input type="date" value={f.to} onChange={set('to')} /></label>
        <label>比較分組<select value={f.group_by} onChange={set('group_by')}><option value="strategy_version_id">策略版本</option><option value="account_id">帳戶</option></select></label>
      </div>
      {!sm ? <div className="dim">載入中…</div> : (<>
        <div className="cards" data-testid="report-cards">
          <div><span>已平交易數</span><b data-testid="rp-closed">{sm.closed_trades}</b></div>
          <div><span>勝率</span><b>{pct(sm.win_rate)}</b></div>
          <div><span>淨損益（保守主結果）</span><b className={Number(sm.net_pnl) >= 0 ? 'up' : 'down'} data-testid="rp-net">{fmtN(sm.net_pnl)}</b></div>
          <div><span>平均 R（有效樣本）</span><b>{sm.avg_r == null ? 'N/A' : sm.avg_r.toFixed(2)}（{sm.r_samples}）</b></div>
          <div><span>Profit Factor</span><b>{sm.profit_factor == null ? 'N/A' : sm.profit_factor.toFixed(2)}</b></div>
          <div><span>最大回撤（各回測中最大）</span><b>{pct(r.max_drawdown)}</b></div>
          <div><span>不確定筆數</span><b data-testid="rp-uncertain">{sm.uncertain_trades}</b></div>
          <div><span>樂觀對照淨損益</span><b data-testid="rp-opt">{fmtN(sm.optimistic_net)}</b></div>
          <div><span>未估筆數</span><b>{sm.unestimated_trades}</b></div>
          <div><span>未平倉回測</span><b>{r.open_positions}</b></div>
          <div><span>總費用</span><b>{fmtN(sm.fees, 4)}</b></div>
          <div><span>成本設定</span><b className="small">{r.cost_settings.map((c: any) => `費 ${c.fee_bps}/滑 ${c.slip_bps} bps`).join('；') || '—'}</b></div>
        </div>
        {r.cost_settings.some((c: any) => Number(c.fee_bps) === 0 && Number(c.slip_bps) === 0) && <div className="banner warn">⚠ 含未計成本（0 bps）的回測，績效偏樂觀。</div>}
        {r.excluded.length > 0 && <div className="banner err">已排除 {r.excluded.length} 個回測（行情缺漏或來源變更，不得列入績效）：{r.excluded.map((x: any) => x.name).join('、')}</div>}
        {Object.keys(r.groups).length > 0 && (<><h4>分組比較</h4>
          <table><thead><tr><th>分組</th><th>已平</th><th>勝率</th><th>淨損益</th><th>平均 R（樣本）</th><th>PF</th><th>最大回撤</th></tr></thead><tbody>
            {Object.entries(r.groups).map(([k, g]: any) => <tr key={k}><td>{g.label}</td><Metrics m={g} /></tr>)}
          </tbody></table></>)}
        <h4>各回測資金曲線（已實現；不同回測不拼接）</h4>
        <div className="curves">
          {r.backtests.filter((b: any) => b.closed_trades > 0).slice(0, 12).map((b: any) => (
            <div key={b.id} className="curve-card"><div className="small"><b>{b.name}</b> · {b.strategy_label} · 起始 {fmtN(b.initial)} · 淨 {fmtN(b.net_pnl)} · 回撤 {pct(b.max_drawdown)}{b.open_position ? ' · 有未平倉' : ''}</div><Curve pts={b.curve} initial={b.initial} /></div>
          ))}
          {!r.backtests.some((b: any) => b.closed_trades > 0) && <div className="dim">此篩選條件下沒有已平交易。</div>}
        </div>
        <h4>交易明細</h4>
        <div className="scroll"><table className="small"><thead><tr><th>回測</th><th>策略版本</th><th>方向</th><th>數量</th><th>進場（台北）</th><th>進場價</th><th>平倉</th><th>原因</th><th>淨損益</th><th>R</th><th>風險</th><th>備註</th></tr></thead><tbody>
          {r.trades.map((t: any) => <tr key={t.backtest_id + t.id}><td>{t.backtest_name}</td><td>{t.strategy_label}</td><td>{t.side}</td><td>{t.qty}</td><td>{fmtT(t.entry_T)}</td><td>{fmtN(t.entry_price, 1)}</td><td>{fmtT(t.closed_T)}</td><td>{t.exits.map((e: any) => e.reason).join('/')}</td>
            <td className={Number(t.net) > 0 ? 'up' : Number(t.net) < 0 ? 'down' : ''}>{fmtN(t.net)}</td><td>{t.r ?? 'N/A'}</td><td>{t.risk ? fmtN(t.risk) : '—'}</td><td>{t.uncertain ? (t.alt_net != null ? `順序不明，對照 ${fmtN(t.alt_net)}` : '先後不明（未估）') : ''} {t.notes}</td></tr>)}
        </tbody></table></div>
        {r.notes.map((n: string, i: number) => <div key={i} className="dim small">※ {n}</div>)}
      </>)}
    </Modal>
  )
}

// ---------------------------------------------------------------- 備份
export function BackupDialog() {
  const [list, setList] = useState<any[]>([])
  const [rep, setRep] = useState<any>(null)
  const s = useApp.getState()
  const load = () => api.backups().then(setList)
  useEffect(() => { void load() }, [])
  return (
    <Modal title="備份、匯出與匯入">
      <div className="btns">
        <button className="primary" data-testid="export" onClick={() => api.exportData().then((r) => { s.toast('ok', `已匯出 ${r.name}`, r.url); void load() }).catch((e) => s.toast('err', e.message))}>手動匯出</button>
        <label className="filebtn">選擇備份檔匯入…<input type="file" accept=".zip" data-testid="import-file" onChange={async (e) => {
          const file = e.target.files?.[0]; e.target.value = ''
          if (!file) return
          try { setRep(await api.importInspect(file)) } catch (err) { s.toast('err', (err as Error).message) }
        }} /></label>
      </div>
      <div className="dim small">匯出不重複打包行情，只附官方來源與雜湊清單。每日首次啟動自動備份，保留最近三份成功快照。</div>
      {rep && (
        <div className={`banner ${rep.ok ? '' : 'err'}`} data-testid="import-report">
          {rep.ok ? (<>
            <b>驗證通過。</b> 新增回測 {rep.new_backtests}、更新 {rep.updated_backtests}、相同略過 {rep.same_backtests}、保留本機較新練習 {rep.skipped_practice}。
            {rep.market_issues.map((m: string, i: number) => <div key={i}>⚠ {m}</div>)}
            <div className="btns"><button className="primary" data-testid="import-apply" onClick={async () => {
              if (!window.confirm('確認匯入？會先自動備份目前資料；不會移除本機已有的正式紀錄。')) return
              try { const r = await api.importApply(rep.token); s.toast('ok', `匯入完成（匯入前備份：${r.pre_import_backup}）`); setRep(null); void load(); const st = await api.settings(); useApp.setState({ settings: st }) } catch (err) { s.toast('err', (err as Error).message) }
            }}>確認匯入</button><button onClick={() => setRep(null)}>取消</button></div>
          </>) : (<><b>已拒絕匯入，本機資料未變更。</b>{[...rep.errors, ...rep.conflicts].map((m: string, i: number) => <div key={i}>✗ {m}</div>)}</>)}
        </div>
      )}
      <h4>本機備份檔</h4>
      <table className="small"><thead><tr><th>檔名</th><th>大小</th><th>時間</th><th /></tr></thead><tbody>
        {list.map((b) => <tr key={b.name}><td>{b.name}</td><td>{(b.size / 1024).toFixed(1)} KB</td><td>{new Date(b.mtime).toLocaleString('zh-TW')}</td><td><a href={`/files/backups/${b.name}`}>下載</a></td></tr>)}
        {!list.length && <tr><td colSpan={4} className="dim">尚無備份</td></tr>}
      </tbody></table>
    </Modal>
  )
}

// ---------------------------------------------------------------- 設定
export function SettingsDialog() {
  const s = useApp()
  const [tab, setTab] = useState('chart')
  const [sessions, setSessions] = useState<any[]>(s.settings.sessions || [])
  const disp = s.settings.session_display || {}, lv = s.settings.levels || {}
  const saveS = (next: any[]) => { setSessions(next); s.saveSetting('sessions', next).catch((e) => s.toast('err', e.message)) }
  const upd = (i: number, patch: any) => saveS(sessions.map((x, j) => (j === i ? { ...x, ...patch } : x)))
  const [fav, setFav] = useState(s.ui.favorites.join(', '))
  const [texts, setTexts] = useState(s.ui.texts.join('\n'))
  return (
    <Modal title="設定" wide>
      <div className="seg">{[['chart', '圖表與指標'], ['sessions', '時段工具'], ['levels', '關鍵價位'], ['texts', 'SMC 文字樣板']].map(([k, l]) => <button key={k} className={tab === k ? 'on' : ''} onClick={() => setTab(k)}>{l}</button>)}</div>
      {tab === 'chart' && (<div className="form one">
        <label className="chk"><input type="checkbox" checked={s.ui.showVolume} onChange={(e) => s.setUi({ showVolume: e.target.checked })} />顯示 Volume（當根累加已知量）</label>
        <label className="chk"><input type="checkbox" checked={s.ui.rsi.show} onChange={(e) => s.setUi({ rsi: { ...s.ui.rsi, show: e.target.checked } })} />顯示 RSI（Wilder）</label>
        <label>RSI 期間<input type="number" min={2} max={500} value={s.ui.rsi.period} onChange={(e) => { const p = Math.max(2, Math.min(500, Number(e.target.value) || 14)); s.setUi({ rsi: { ...s.ui.rsi, period: p } }) }} /></label>
        <label>RSI 當根<select value={s.ui.rsi.live ? '1' : '0'} onChange={(e) => s.setUi({ rsi: { ...s.ui.rsi, live: e.target.value === '1' } })}><option value="1">即時暫算（不寫入平滑序列）</option><option value="0">只顯示收盤值</option></select></label>
        <label>收藏週期（逗號分隔，依序顯示）<input value={fav} onChange={(e) => setFav(e.target.value)} onBlur={async () => { const list = fav.split(',').map((x) => validTf(x.trim())).filter(Boolean) as string[]; if (list.length) { s.setUi({ favorites: [...new Set(list)] }); setFav([...new Set(list)].join(', ')) } }} /></label>
        <div className="dim small">標準週期：1m、3m、5m、15m、30m、1H、2H、4H、6H、8H、12H、1D、1W、1M。自訂支援整數分鐘、小時、日，以 UTC 1970-01-01 00:00 為錨點；非標準週期可能與外部圖表不同。</div>
      </div>)}
      {tab === 'sessions' && (<>
        <table className="small sess"><thead><tr><th>開</th><th>名稱</th><th>類型</th><th>IANA 時區</th><th>開始</th><th>結束</th><th>色</th><th>透明度</th><th>排除週末</th><th /></tr></thead><tbody>
          {sessions.map((x, i) => <tr key={x.id}>
            <td><input type="checkbox" checked={x.enabled} onChange={(e) => upd(i, { enabled: e.target.checked })} /></td>
            <td><input value={x.name} onChange={(e) => upd(i, { name: e.target.value })} /></td>
            <td>{x.type === 'open' ? '開盤線' : '區間'}</td>
            <td><input value={x.tz} onBlur={(e) => upd(i, { tz: e.target.value })} onChange={(e) => setSessions(sessions.map((y, j) => (j === i ? { ...y, tz: e.target.value } : y)))} /></td>
            <td><input type="time" value={x.start} onChange={(e) => upd(i, { start: e.target.value, ...(x.type === 'open' ? { end: e.target.value } : {}) })} /></td>
            <td>{x.type === 'open' ? '—' : <input type="time" value={x.end} onChange={(e) => upd(i, { end: e.target.value })} />}</td>
            <td><input type="color" value={x.color} onChange={(e) => upd(i, { color: e.target.value })} /></td>
            <td><input type="number" step={0.01} min={0} max={1} value={x.opacity} onChange={(e) => upd(i, { opacity: Number(e.target.value) })} /></td>
            <td><input type="checkbox" checked={!!x.weekdays_only} onChange={(e) => upd(i, { weekdays_only: e.target.checked })} /></td>
            <td>{x.id.startsWith('custom') && <button className="link" onClick={() => saveS(sessions.filter((_, j) => j !== i))}>刪除</button>}</td>
          </tr>)}
        </tbody></table>
        <div className="btns"><button onClick={() => saveS([...sessions, { id: 'custom' + Date.now(), name: '自訂時段', type: 'range', tz: 'Asia/Taipei', start: '09:00', end: '12:00', enabled: true, weekdays_only: false, color: '#14b8a6', opacity: 0.08 }])}>＋ 自訂時段</button></div>
        <div className="form">
          {[['background', '背景'], ['box', '區間框（高低）'], ['open_close_lines', '開收盤垂直線'], ['open_price_line', '開盤價線'], ['hl_extend', '高低點延伸線']].map(([k, l]) => (
            <label key={k} className="chk"><input type="checkbox" checked={!!disp[k]} onChange={(e) => s.saveSetting('session_display', { ...disp, [k]: e.target.checked })} />{l}</label>
          ))}
          <label>延伸終點<select value={disp.extend_mode} onChange={(e) => s.saveSetting('session_display', { ...disp, extend_mode: e.target.value })}>
            <option value="day_end">所在地當日結束</option><option value="next_session">下次同時段開始</option><option value="first_touch">首次觸及（含相等）</option><option value="first_break">首次突破（影線嚴格越過）</option></select></label>
        </div>
        <div className="dim small">依歷史 IANA 時區分別換算（含夏令時間）。時段中只用已知高低，時段結束才固定。交易所開盤線為平日時間參考，首版不處理特殊休市。時段工具在 1H 以下（含）週期顯示。</div>
      </>)}
      {tab === 'levels' && (<div className="form one">
        {[['session_hl', 'Session High / Low 延伸線'], ['pdh_pdl', 'PDH / PDL（前一 UTC 日高低）'], ['pwh_pwl', 'PWH / PWL（前一 UTC 週高低）'], ['daily_open', 'Daily Open'], ['weekly_open', 'Weekly Open']].map(([k, l]) => (
          <label key={k} className="chk"><input type="checkbox" checked={!!lv[k]} onChange={(e) => s.saveSetting('levels', { ...lv, [k]: e.target.checked })} />{l}</label>
        ))}
        <div className="dim small">日週跟隨 UTC 聚合（台北 08:00 換日、週一 08:00 換週）。前日與前週只用已收完整區間；當日或當週開盤價在首根 1m 可見後才顯示。</div>
      </div>)}
      {tab === 'texts' && (<div className="form one">
        <label>可重用文字（每行一個；Swing、BOS、CHoCH、OB、FVG、Liquidity Sweep 等由你自行判讀標註）<textarea rows={10} value={texts} onChange={(e) => setTexts(e.target.value)} onBlur={() => s.setUi({ texts: texts.split('\n').map((x) => x.trim()).filter(Boolean) })} /></label>
        <div className="dim small">本工具不提供自動 SMC 訊號、策略判斷或下單。</div>
      </div>)}
    </Modal>
  )
}

// ---------------------------------------------------------------- 其他
export function SeenDialog() {
  const bt = useApp((s) => s.bt)
  const s = useApp.getState()
  if (!bt) return null
  return (
    <Modal title="提示：即將進入看過的區間">
      <div>此正式回測接下來的時間與你先前播放過的區間重疊。你仍可繼續，此提示每個回測只出現一次。</div>
      <div className="scroll small">{(bt.seen_overlaps || []).map((o) => <div key={o.id}>· {o.mode === 'formal' ? '正式' : '練習'}「{o.name}」：{fmtT(o.from)} ～ {fmtT(o.to)}</div>)}</div>
      <div className="btns end"><button className="primary" data-testid="seen-ack" onClick={async () => { await s.op('ack_seen', {}); close() }}>我了解，繼續</button></div>
    </Modal>
  )
}

export function RewindDialog() {
  const bt = useApp((s) => s.bt)
  const s = useApp.getState()
  const [n, setN] = useState('15')
  const [dt, setDt] = useState('')
  if (!bt) return null
  const go = (to: number) => { close(); void s.rewind(Math.max(bt.start_T, to - (to % MIN))) }
  return (
    <Modal title="回退（僅練習模式）">
      <div className="dim small">以起始狀態與操作紀錄重建目標時點：還原餘額、訂單、持倉、成交、提醒與繪圖。回退到該分鐘結算後、該時點人工操作之前。已看過的區間紀錄不會被抹除。</div>
      <div className="btns"><button data-testid="rw-start" onClick={() => go(bt.start_T)}>回到本次起點 {fmtT(bt.start_T)}</button></div>
      <div className="btns"><input value={n} onChange={(e) => setN(e.target.value.replace(/\D/g, ''))} style={{ width: 70 }} /> <button data-testid="rw-n" onClick={() => go(bt.T - Number(n) * MIN)}>回退 N 分鐘</button></div>
      <div className="btns"><input type="datetime-local" value={dt} onChange={(e) => setDt(e.target.value)} /> <button disabled={!dt} onClick={() => go(Date.parse(dt + ':00Z') - TPE)}>回退到指定時間（台北）</button></div>
    </Modal>
  )
}

export function HelpDialog() {
  return (
    <Modal title="說明、快捷鍵與授權" wide>
      <h4>快捷鍵</h4>
      <table className="small"><tbody>
        {[['Space', '播放 / 暫停'], ['→', 'Next Bar（作用中圖的下一個收盤邊界）'], ['Shift + →', '+1 分鐘'], ['Alt+T / H / J / V / R / F', '趨勢線 / 水平線 / 水平射線 / 垂直線 / 矩形 / Fibonacci'], ['Esc', '取消繪圖、回到游標'], ['矩形右邊界', '預設停在你畫的位置；選取後拉四邊中點的方塊可單獨調整一邊。上方工具列或右鍵選單可切換「向右延伸」'], ['Delete', '刪除選取的繪圖物件'], ['Ctrl+Z / Ctrl+Y', '繪圖復原 / 重做（不可撤銷成交）'], ['Ctrl+C / Ctrl+V', '複製 / 貼上選取的繪圖物件'], ['Alt+S', '截圖（存入資料目錄 screenshots）'], ['滑鼠右鍵', '價格提醒、暫停價、預填限價單、物件操作、重設檢視'], ['滾輪 / 拖曳座標軸', '時間軸與價格軸縮放']].map(([k, v]) => <tr key={k}><td><kbd>{k}</kbd></td><td>{v}</td></tr>)}
      </tbody></table>
      <h4>模型限制（首版簡化模型）</h4>
      <ul className="small">
        <li>僅模擬，不送出真實委託；無帳號、雲端、API Key 或實盤交易。</li>
        <li>所有訂單以成交價 1m OHLC 判斷，不使用標記價格；無排隊、深度或真實流動性模擬。</li>
        <li>不含資金費率。全倉強平為簡化模型：以成交價（非標記價格）與固定 0.4% 維持保證金率判斷，強平後餘額歸零。加入強平功能前建立的舊回測不套用。</li>
        <li>同一分鐘 TP、SL 皆觸及時主帳採 SL 並另記 TP 對照；盤中限價進場無法證明先後時留倉並標記未估。</li>
        <li>時間一律以後端保存的整分鐘界線 T 截斷，前端拿不到 T 之後的行情。</li>
      </ul>
      <h4>授權</h4>
      <div className="small">圖表使用 <a href="https://www.tradingview.com/" target="_blank" rel="noreferrer">TradingView</a> Lightweight Charts™（Apache License 2.0，Copyright © 2025 TradingView, Inc.）。完整 LICENSE 與 NOTICE 請見專案 <code>licenses/</code> 目錄。行情來源：Binance 公開歷史資料（data.binance.vision）。</div>
    </Modal>
  )
}
