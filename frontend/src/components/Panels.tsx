import { useEffect, useState } from 'react'
import type React from 'react'
import { api, fmtN, fmtT, uid } from '../api'
import type { Drawing } from '../api'
import { TOOLS, typeLabel } from '../chart/drawings'
import { describeEvent, useApp } from '../store'
import { Icon } from './Icons'

const TOOL_GROUPS = [['cursor'], ['trend', 'ray', 'hline', 'hray', 'vline'], ['rect', 'fib', 'text'], ['long', 'short']]
const PALETTE = ['#2962ff', '#089981', '#f23645', '#f59e0b', '#a855f7', '#e5e7eb']

export function LeftToolbar() {
  const tool = useApp((s) => s.tool)
  const magnet = useApp((s) => s.ui.magnet)
  const s = useApp.getState()
  const undoN = useApp((x) => x.undo.length), redoN = useApp((x) => x.redo.length)
  return (
    <aside className="lefttb">
      {TOOL_GROUPS.map((g, gi) => (
        <div className="tool-grp" key={gi}>
          {g.map((id) => {
            const t = TOOLS.find((x) => x.id === id)!
            return <button key={t.id} className={tool === t.id ? 'on' : ''} data-testid={`tool-${t.id}`} aria-label={t.label} data-tip={t.label} data-key={t.key || undefined} onClick={() => useApp.setState({ tool: t.id })}><Icon name={t.id} size={22} /></button>
          })}
        </div>
      ))}
      <div className="tool-grp">
        <button className={magnet ? 'on' : ''} aria-label="磁吸 OHLC" data-tip="磁吸 OHLC" onClick={() => s.setUi({ magnet: !magnet })}><Icon name="magnet" size={22} /></button>
        <button disabled={!undoN} aria-label="復原繪圖" data-tip="復原繪圖（不可撤銷成交）" data-key="Ctrl+Z" onClick={() => void s.undoDraw()}><Icon name="undo" size={22} /></button>
        <button disabled={!redoN} aria-label="重做繪圖" data-tip="重做繪圖" data-key="Ctrl+Y" onClick={() => void s.redoDraw()}><Icon name="redo" size={22} /></button>
        <button aria-label="物件清單" data-tip="物件清單" onClick={() => { s.setUi({ bottomOpen: true }); window.dispatchEvent(new CustomEvent('brl-tab', { detail: 'objects' })) }}><Icon name="list" size={22} /></button>
      </div>
    </aside>
  )
}

export function SelectionBar() {
  const sel = useApp((s) => (s.selected ? s.bt?.drawings[s.selected] : null))
  const texts = useApp((s) => s.ui.texts)
  const s = useApp.getState()
  const [txt, setTxt] = useState('')
  useEffect(() => { setTxt(sel?.text || '') }, [sel?.id, sel?.text])
  if (!sel) return null
  const put = (patch: Partial<Drawing>) => void s.putDrawing({ ...sel, ...patch })
  const setColor = (c: string) => put({ color: c, ...(sel.type === 'rect' ? { fill: c + '2e' } : {}) })
  const hasText = ['text', 'rect', 'hline', 'hray', 'vline'].includes(sel.type)
  return (
    <div className="selbar" data-testid="selbar" onMouseDown={(e) => e.stopPropagation()}>
      <span className="sel-type">{typeLabel(sel.type)}</span>
      <i className="sep" />
      {PALETTE.map((c) => <button key={c} className={`sw ${sel.color.toLowerCase() === c ? 'on' : ''}`} style={{ background: c }} title={c} onClick={() => setColor(c)} />)}
      <input type="color" value={sel.color} title="自訂顏色" onChange={(e) => setColor(e.target.value)} />
      <select value={sel.width} title="線寬" onChange={(e) => put({ width: Number(e.target.value) })}>{[1, 2, 3, 4].map((w) => <option key={w} value={w}>{w}px</option>)}</select>
      <button className={`ico ${sel.dash ? 'on' : ''}`} title="虛線" onClick={() => put({ dash: !sel.dash })}><Icon name="dash" /></button>
      {(sel.type === 'rect' || sel.type === 'fib') && <button className={sel.extend ? 'on' : ''} data-testid="sel-extend" title={sel.extend ? '目前一路延伸到畫面最右邊；按一下改回固定右邊界' : '目前使用你畫的右邊界；按一下改為一路延伸到最右邊'} onClick={() => put({ extend: !sel.extend })}><Icon name="extend" size={16} />向右延伸</button>}
      {hasText && (<>
        <i className="sep" />
        <input className="txt" value={txt} placeholder="文字" onChange={(e) => setTxt(e.target.value)} onBlur={() => txt !== (sel.text || '') && put({ text: txt })} onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); e.stopPropagation() }} />
        <select value="" title="套用可重用文字（BOS、CHoCH、OB…）" onChange={(e) => e.target.value && put({ text: e.target.value })}>
          <option value="">樣板</option>{texts.map((t) => <option key={t}>{t}</option>)}
        </select>
      </>)}
      <i className="sep" />
      <button className={`ico ${sel.locked ? 'on' : ''}`} title="鎖定" onClick={() => put({ locked: !sel.locked })}><Icon name={sel.locked ? 'lock' : 'unlock'} /></button>
      <button className="ico" title="隱藏（可在物件清單恢復）" onClick={() => { put({ hidden: true }); useApp.setState({ selected: null }) }}><Icon name="eyeOff" /></button>
      <button className="ico" title="複製（Ctrl+C / Ctrl+V）" onClick={() => void s.putDrawing({ ...sel, id: uid(), locked: false, points: sel.points.map((p) => ({ ...p, p: p.p * 1.002 })), sl: sel.sl != null ? sel.sl * 1.002 : undefined })}><Icon name="copy" /></button>
      <button className="ico" title="將目前樣式存為此工具的預設" onClick={() => { const { color, width, dash, fill, extend, fontSize } = sel; s.setUi({ styles: { ...s.ui.styles, [sel.type]: { color, width, dash, fill, extend, fontSize } } }); s.toast('ok', '已儲存為預設樣式') }}><Icon name="star" /></button>
      <button className="ico danger" title="刪除（Delete）" onClick={() => void s.deleteDrawing(sel.id)}><Icon name="trash" /></button>
    </div>
  )
}

export function OrderPanel() {
  const bt = useApp((s) => s.bt)
  const prefill = useApp((s) => s.orderPrefill)
  const s = useApp.getState()
  const [side, setSide] = useState<'long' | 'short'>('long')
  const [typ, setTyp] = useState<'market' | 'limit'>('market')
  const [f, setF] = useState({ qty: '0.01', limit: '', sl: '', tp: '' })
  const [prot, setProt] = useState({ sl: '', tp: '' })
  const [closeQty, setCloseQty] = useState('')
  const [pct, setPct] = useState('')
  const [alertP, setAlertP] = useState('')
  useEffect(() => {
    if (!prefill) return
    if (prefill.side) setSide(prefill.side)
    if (prefill.limit) setTyp('limit')
    setF((x) => ({ ...x, limit: prefill.limit ?? x.limit, sl: prefill.sl ?? x.sl, tp: prefill.tp ?? x.tp }))
  }, [prefill])
  const pos = bt?.position
  useEffect(() => { setProt({ sl: pos?.sl ?? '', tp: pos?.tp ?? '' }) }, [pos?.sl, pos?.tp, pos?.trade_id])
  if (!bt) return <aside className="rightp"><div className="pad dim">開啟或建立回測後即可下模擬單。</div></aside>
  const ref = typ === 'limit' && Number(f.limit) ? Number(f.limit) : Number(bt.last_close)
  const qty = Number(f.qty) || 0
  const notional = ref * qty
  const lev = bt.leverage || 1
  const margin = notional / lev
  // 預估強平價（全倉）：權益降到維持保證金（名目 × 0.4%）時的價格；實際以成交後後端計算為準
  const estLiq = bt.liquidation && qty > 0 && ref > 0
    ? (side === 'long' ? (ref * qty - Number(bt.balance)) / (qty * 0.996) : (Number(bt.balance) + ref * qty) / (qty * 1.004)) : null
  const applyPct = (raw: string) => {
    setPct(raw)
    const p = Number(raw)
    if (!(p > 0) || !(ref > 0)) return
    // 保證金 = 餘額 × %；數量 = 保證金 × 槓桿 ÷ 參考價，向下取到 0.001，並預留進場費
    const feeRate = Number(bt.fee_bps) / 10000
    const q = Math.floor((Number(bt.balance) * Math.min(p, 100) / 100) / (ref * (1 / lev + (p >= 100 ? feeRate : 0))) * 1000) / 1000
    setF((x) => ({ ...x, qty: q > 0 ? String(q) : '0' }))
  }
  const risk = f.sl ? Math.abs(ref - Number(f.sl)) * qty : null
  const rr = f.sl && f.tp && Number(f.sl) !== ref ? Math.abs(Number(f.tp) - ref) / Math.abs(ref - Number(f.sl)) : null
  const noCost = Number(bt.fee_bps) === 0 && Number(bt.slip_bps) === 0
  const eo = bt.entry_order
  const payload = () => ({ side, order_type: typ, qty: f.qty, limit: typ === 'limit' ? f.limit : null, sl: f.sl || null, tp: f.tp || null })
  const inp = (k: keyof typeof f, label: string, tid: string, ph = '') => (
    <label>{label}<input data-testid={tid} value={f[k]} placeholder={ph} inputMode="decimal" onChange={(e) => setF({ ...f, [k]: e.target.value.trim() })} /></label>
  )
  return (
    <aside className="rightp">
      <div className="acct">
        <div className="eq"><span><Icon name="wallet" size={14} />權益（USDT）<em className="lev">{bt.leverage || 1}x 全倉</em></span><b>{fmtN(bt.equity)}</b></div>
        <div><span>已實現餘額</span><b data-testid="balance">{fmtN(bt.balance)}</b></div>
        <div><span>未實現損益</span><b className={Number(bt.unrealized) > 0 ? 'up' : Number(bt.unrealized) < 0 ? 'down' : ''}>{fmtN(bt.unrealized)}</b></div>
        <div><span>最新收盤</span><b data-testid="last-close">{fmtN(bt.last_close, 1)}</b></div>
      </div>
      {noCost
        ? <div className="banner warn" data-testid="nocost">⚠ 未計成本：費率與滑價皆為 0 bps，績效會比實際樂觀。</div>
        : <div className="banner">成本：費率 {bt.fee_bps} bps、滑價 {bt.slip_bps} bps、槓桿 {bt.leverage || 1}x（建立回測時固定）</div>}
      {Number(bt.balance) <= 0 && <div className="banner err">餘額非正，不得再開倉。若為強平所致，此回測已結束，請建立新回測。</div>}
      {bt.data_issues && bt.data_issues.length > 0 && <div className="banner err">行情與此回測使用時不符或缺失：僅可檢視，無法下單或續播。</div>}
      <div className="sec">
        <h4>模擬下單 <small className="dim">僅模擬，不送出真實委託</small></h4>
        <div className="seg">
          <button className={side === 'long' ? 'on buy' : ''} data-testid="side-long" onClick={() => setSide('long')}>做多 Long</button>
          <button className={side === 'short' ? 'on sell' : ''} data-testid="side-short" onClick={() => setSide('short')}>做空 Short</button>
        </div>
        <div className="seg">
          <button className={typ === 'market' ? 'on' : ''} data-testid="type-market" onClick={() => setTyp('market')}>市價</button>
          <button className={typ === 'limit' ? 'on' : ''} data-testid="type-limit" onClick={() => setTyp('limit')}>限價</button>
        </div>
        <label>保證金佔餘額 %<span className="row2"><input data-testid="pct" value={pct} placeholder="例：2" inputMode="decimal" onChange={(e) => applyPct(e.target.value.trim())} />
          {[1, 2, 5, 10].map((p) => <button key={p} type="button" className={pct === String(p) ? 'on' : ''} onClick={() => applyPct(String(p))}>{p}%</button>)}</span></label>
        <label>數量（BTC）<input data-testid="qty" value={f.qty} inputMode="decimal" onChange={(e) => { setPct(''); setF({ ...f, qty: e.target.value.trim() }) }} /></label>
        {typ === 'limit' && inp('limit', '限價', 'limit')}
        {inp('sl', 'SL（選填）', 'sl', '未設定則 R 顯示 N/A')}
        {inp('tp', 'TP（選填）', 'tp')}
        <div className="calc dim">{lev}x · 名目 {fmtN(notional)} USDT · 保證金 {fmtN(margin)}{estLiq != null && estLiq > 0 && <> · 預估強平 {fmtN(estLiq, 1)}（{((estLiq / ref - 1) * 100).toFixed(2)}%）</>}{risk != null && <> · 風險 {fmtN(risk)}</>}{rr != null && isFinite(rr) && <> · RR {rr.toFixed(2)}</>}</div>
        {!pos && !eo && <button className={`submit ${side === 'long' ? 'buy' : 'sell'}`} data-testid="submit-order" onClick={() => void s.op('place_order', payload())}>送出模擬{typ === 'market' ? '市價' : '限價'}單</button>}
        {!pos && eo && (<div className="row2">
          <button data-testid="modify-order" onClick={() => void s.op('modify_order', { qty: f.qty, limit: typ === 'limit' ? f.limit : null, sl: f.sl || null, tp: f.tp || null })}>以上方數值改單</button>
          <button data-testid="cancel-order" onClick={() => void s.op('cancel_order', { order_id: eo.id })}>撤單</button>
        </div>)}
        {pos && <div className="dim small">已有持倉：首版不加碼、不對沖，只能調整保護單或減倉。</div>}
        <div className="dim small">在 {fmtT(bt.T, false)} 送出的委託，最早作用於下一根 1m（{fmtT(bt.T, false)} 起）。市價以下一根 Open 成交。</div>
      </div>
      {eo && !pos && (
        <div className="sec" data-testid="pending">
          <h4>待進場單</h4>
          <div className="kv">{eo.side === 'long' ? '買入' : '賣出'} {eo.type === 'limit' ? `限價 ${fmtN(eo.limit, 1)}` : '市價'} × {eo.qty}　SL {eo.sl ?? '—'}　TP {eo.tp ?? '—'}</div>
          <div className="dim small">生效界線：{fmtT(eo.placed_T)}</div>
        </div>
      )}
      {pos && (
        <div className="sec" data-testid="position">
          <h4>持倉</h4>
          <div className="kv"><b className={pos.side === 'long' ? 'up' : 'down'}>{pos.side === 'long' ? 'Long' : 'Short'}</b> {pos.qty} BTC @ {fmtN(pos.entry_price, 1)}</div>
          {bt.liq_price && <div className="kv" data-testid="liq-price" style={{ color: '#f59e0b' }}>全倉強平價 {fmtN(bt.liq_price, 1)}（距最新價 {((Number(bt.liq_price) / Number(bt.last_close) - 1) * 100).toFixed(2)}%）</div>}
          <div className="row2">
            <label>SL<input data-testid="pos-sl" value={prot.sl} onChange={(e) => setProt({ ...prot, sl: e.target.value.trim() })} /></label>
            <label>TP<input data-testid="pos-tp" value={prot.tp} onChange={(e) => setProt({ ...prot, tp: e.target.value.trim() })} /></label>
          </div>
          <button data-testid="set-protect" onClick={() => void s.op('set_protection', { sl: prot.sl || null, tp: prot.tp || null })}>更新 SL / TP（不改初始風險）</button>
          <div className="row2">
            <label>減倉數量<input data-testid="close-qty" value={closeQty} placeholder="留空 = 全部" onChange={(e) => setCloseQty(e.target.value.trim())} /></label>
            <button data-testid="close-pos" onClick={() => void s.op('close_position', { qty: closeQty || null })}>市價平倉</button>
          </div>
          {bt.reduce_orders.map((r) => <div key={r.id} className="dim small">待成交減倉 {r.qty}（下一根 Open）<button className="link" onClick={() => void s.op('cancel_order', { order_id: r.id })}>取消</button></div>)}
        </div>
      )}
      <div className="sec">
        <h4>價格提醒 / 指定價格暫停</h4>
        <div className="row2">
          <input value={alertP} placeholder="價格" data-testid="alert-price" onChange={(e) => setAlertP(e.target.value.trim())} />
          <button data-testid="add-alert" onClick={() => { if (alertP) void s.op('add_alert', { price: alertP, kind: 'alert' }).then((ok) => ok && setAlertP('')) }}>＋提醒</button>
          <button onClick={() => { if (alertP) void s.op('add_alert', { price: alertP, kind: 'stop_price' }).then((ok) => ok && setAlertP('')) }}>＋暫停價</button>
        </div>
        <div className="dim small">一次性；自設定後下一個新分鐘開始判斷，跳空亦觸發。</div>
      </div>
      <div className="sec">
        <h4>事件暫停</h4>
        <div className="checks">
          {([['limit_fill', '限價成交'], ['sl', 'SL'], ['tp', 'TP'], ['partial_close', '部分平倉'], ['alert', '價格提醒'], ['stop_price', '指定價格'], ['session', '時段起訖'], ['market_fill', '市價成交']] as const).map(([k, l]) => (
            <label key={k}><input type="checkbox" checked={!!bt.config.pause?.[k]} onChange={async (e) => {
              const pause = { ...bt.config.pause, [k]: e.target.checked }
              const cfg = await api.setConfig(bt.id, { pause })
              useApp.setState({ bt: { ...useApp.getState().bt!, config: cfg } })
            }} />{l}</label>
          ))}
        </div>
      </div>
      {bt.strategy?.checklist?.length > 0 && (
        <div className="sec checklist">
          <h4>{bt.strategy.strategy_name} v{bt.strategy.version} · 人工 Checklist</h4>
          {(bt.strategy.checklist as string[]).map((c, i) => <label key={i}><input type="checkbox" />{c}</label>)}
          <div className="dim small">僅供自我檢核，不影響下單，也不會自動判斷。</div>
        </div>
      )}
      <div className="sec dim small">
        簡化模型：以成交價 1m OHLC 判斷，無排隊、深度與資金費率；全倉強平以成交價及固定 0.4% 維持保證金率估算，強平後餘額歸零；同一分鐘先後不明時採保守結果並另記對照。
      </div>
    </aside>
  )
}

export function BottomPanel() {
  const bt = useApp((s) => s.bt)
  const s = useApp.getState()
  const [tab, setTab] = useState('trades')
  useEffect(() => {
    const h = (e: Event) => setTab((e as CustomEvent).detail)
    window.addEventListener('brl-tab', h)
    return () => window.removeEventListener('brl-tab', h)
  }, [])
  const tabs: [string, string][] = [['position', '持倉'], ['orders', '委託'], ['trades', '交易紀錄'], ['alerts', '提醒'], ['log', '日誌'], ['objects', '物件清單']]
  const ds = Object.values(bt?.drawings || {})
  const counts: Record<string, number> = {
    position: bt?.position ? 1 : 0, orders: (bt?.entry_order ? 1 : 0) + (bt?.reduce_orders.length || 0), trades: bt?.trades.length || 0,
    alerts: bt?.alerts.filter((a) => a.triggered_T == null).length || 0, objects: ds.length,
  }
  // 拖曳上緣調整面板高度
  const startResize = (e: React.MouseEvent) => {
    e.preventDefault()
    const y0 = e.clientY, h0 = useApp.getState().ui.bottomH || 200
    const mv = (ev: MouseEvent) => s.setUi({ bottomH: Math.max(96, Math.min(Math.round(window.innerHeight * 0.6), h0 + y0 - ev.clientY)) })
    const up = () => { window.removeEventListener('mousemove', mv); window.removeEventListener('mouseup', up); document.body.classList.remove('resizing') }
    document.body.classList.add('resizing')
    window.addEventListener('mousemove', mv); window.addEventListener('mouseup', up)
  }
  return (
    <section className="bottom">
      <div className="resizer" title="拖曳調整高度" onMouseDown={startResize} />
      <div className="tabs">
        {tabs.map(([k, l]) => <button key={k} className={tab === k ? 'on' : ''} data-testid={`tab-${k}`} onClick={() => setTab(k)}>{l}{counts[k] ? <em className="badge">{counts[k]}</em> : null}</button>)}
        <span className="grow" />
        <button className="ico" title="收合面板" onClick={() => s.setUi({ bottomOpen: false })}><Icon name="chevDown" /></button>
      </div>
      <div className="tabbody">
        {!bt ? <div className="dim pad">尚未開啟回測</div> : tab === 'position' ? (
          bt.position ? <table><thead><tr><th>方向</th><th>數量</th><th>進場價</th><th>進場時間</th><th>SL</th><th>TP</th><th>未實現</th></tr></thead>
            <tbody><tr><td className={bt.position.side === 'long' ? 'up' : 'down'}>{bt.position.side === 'long' ? 'Long' : 'Short'}</td><td>{bt.position.qty}</td><td>{fmtN(bt.position.entry_price, 1)}</td><td>{fmtT(bt.position.entry_T)}</td><td>{bt.position.sl ?? '—'}</td><td>{bt.position.tp ?? '—'}</td><td>{fmtN(bt.unrealized)}</td></tr></tbody></table>
            : <div className="dim pad">無持倉</div>
        ) : tab === 'orders' ? (
          bt.entry_order || bt.reduce_orders.length ? <table><thead><tr><th>類型</th><th>方向</th><th>數量</th><th>價格</th><th>SL</th><th>TP</th><th>生效界線</th><th /></tr></thead><tbody>
            {bt.entry_order && <tr><td>{bt.entry_order.type === 'limit' ? '限價進場' : '市價進場'}</td><td>{bt.entry_order.side}</td><td>{bt.entry_order.qty}</td><td>{bt.entry_order.limit ?? '下一根 Open'}</td><td>{bt.entry_order.sl ?? '—'}</td><td>{bt.entry_order.tp ?? '—'}</td><td>{fmtT(bt.entry_order.placed_T)}</td><td><button className="link" onClick={() => void s.op('cancel_order', { order_id: bt.entry_order!.id })}>撤單</button></td></tr>}
            {bt.reduce_orders.map((r) => <tr key={r.id}><td>市價減倉</td><td /><td>{r.qty}</td><td>下一根 Open</td><td /><td /><td>{fmtT(r.placed_T)}</td><td><button className="link" onClick={() => void s.op('cancel_order', { order_id: r.id })}>取消</button></td></tr>)}
          </tbody></table> : <div className="dim pad">無委託</div>
        ) : tab === 'trades' ? (
          bt.trades.length ? <table data-testid="trades-table"><thead><tr><th>#</th><th>方向</th><th>數量</th><th>進場</th><th>進場價</th><th>出場</th><th>出場價</th><th>原因</th><th>費用</th><th>淨損益</th><th>R</th><th>備註</th><th>筆記</th></tr></thead><tbody>
            {[...bt.trades].reverse().map((t) => {
              const fee = Number(t.entry_fee) + t.exits.reduce((a, e) => a + Number(e.fee), 0)
              return (<tr key={t.id}>
                <td>{t.id}</td><td className={t.side === 'long' ? 'up' : 'down'}>{t.side === 'long' ? 'Long' : 'Short'}</td><td>{t.qty}</td>
                <td>{fmtT(t.entry_T)}</td><td>{fmtN(t.entry_price, 1)}</td>
                <td>{t.closed_T != null ? fmtT(t.closed_T) : '持倉中'}</td><td>{t.exits.map((e) => `${fmtN(e.price, 1)}×${e.qty}`).join(' / ') || '—'}</td>
                <td>{t.exits.map((e) => e.reason.toUpperCase()).join('/')}</td><td>{fmtN(fee, 4)}</td>
                <td className={Number(t.net) > 0 ? 'up' : Number(t.net) < 0 ? 'down' : ''}>{t.net != null ? fmtN(t.net) : '—'}</td>
                <td>{t.r ?? (t.closed_T != null ? 'N/A' : '—')}</td>
                <td title={t.uncertain_reason || ''}>{t.uncertain ? (t.alt_net != null ? `⚠ 順序不明（TP 對照 ${fmtN(t.alt_net)}）` : '⚠ 先後不明（未估）') : ''}</td>
                <td><button className="link" onClick={() => { const n = window.prompt('交易筆記', t.notes); if (n != null) void s.op('set_note', { trade_id: t.id, note: n }) }}>{t.notes ? t.notes.slice(0, 24) : '＋'}</button></td>
              </tr>)
            })}
          </tbody></table> : <div className="dim pad">尚無交易</div>
        ) : tab === 'alerts' ? (
          bt.alerts.length ? <table><thead><tr><th>類型</th><th>價格</th><th>方向</th><th>設定時間</th><th>狀態</th><th /></tr></thead><tbody>
            {bt.alerts.map((a) => <tr key={a.id}><td>{a.kind === 'alert' ? '價格提醒' : '指定價格暫停'}</td><td>{fmtN(a.price, 1)}</td><td>{a.dir === 'up' ? '向上（High ≥）' : '向下（Low ≤）'}</td><td>{fmtT(a.created_T)}</td><td>{a.triggered_T ? `已觸發 ${fmtT(a.triggered_T)}` : '等待中'}</td><td><button className="link" onClick={() => void s.op('remove_alert', { alert_id: a.id })}>刪除</button></td></tr>)}
          </tbody></table> : <div className="dim pad">無提醒。可在右側面板或圖表右鍵新增。</div>
        ) : tab === 'log' ? (
          <div className="log" data-testid="log">{[...bt.events].reverse().map((e, i) => <div key={i}><span className="dim">{fmtT(e.T)}</span> {describeEvent(e)}</div>)}{!bt.events.length && <div className="dim pad">尚無事件</div>}</div>
        ) : (
          ds.length ? <table data-testid="objects"><thead><tr><th>類型</th><th>文字</th><th>錨點時間</th><th>價格</th><th /></tr></thead><tbody>
            {ds.map((d) => <tr key={d.id} className={useApp.getState().selected === d.id ? 'sel' : ''} onClick={() => useApp.setState({ selected: d.id })}>
              <td>{typeLabel(d.type)}</td><td>{d.text || ''}</td><td>{fmtT(d.points[0]?.t)}</td><td>{d.points.map((p) => fmtN(p.p, 1)).join(' → ')}</td>
              <td>
                <button className="link" onClick={(e) => { e.stopPropagation(); void s.putDrawing({ ...d, hidden: !d.hidden }) }}>{d.hidden ? '顯示' : '隱藏'}</button>
                <button className="link" onClick={(e) => { e.stopPropagation(); void s.putDrawing({ ...d, locked: !d.locked }) }}>{d.locked ? '解鎖' : '鎖定'}</button>
                <button className="link" onClick={(e) => { e.stopPropagation(); void s.deleteDrawing(d.id) }}>刪除</button>
              </td></tr>)}
          </tbody></table> : <div className="dim pad">尚無繪圖物件</div>
        )}
      </div>
    </section>
  )
}
