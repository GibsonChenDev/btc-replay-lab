import { useEffect } from 'react'
import type React from 'react'
import { api, fmtT, uid } from './api'
import { shooters } from './chart/bus'
import { ChartPane } from './chart/ChartPane'
import { BacktestsDialog, BackupDialog, DataDialog, HelpDialog, NewBacktestDialog, ReportDialog, RewindDialog, SeenDialog, SettingsDialog, StrategiesDialog } from './components/Dialogs'
import { BottomPanel, LeftToolbar, OrderPanel, SelectionBar } from './components/Panels'
import { Icon } from './components/Icons'
import { ReplayBar, TopBar } from './components/TopBar'
import { useApp } from './store'

async function screenshot() {
  const st = useApp.getState()
  const n = st.ui.layout
  const cvs = [...Array(n).keys()].map((i) => shooters.get(i)?.() || null).filter(Boolean) as HTMLCanvasElement[]
  if (!cvs.length) return
  const cols = n === 1 ? 1 : 2
  const w = Math.max(...cvs.map((c) => c.width)), h = Math.max(...cvs.map((c) => c.height))
  const rows = Math.ceil(cvs.length / cols)
  const out = document.createElement('canvas')
  out.width = w * cols; out.height = h * rows + 28
  const g = out.getContext('2d')!
  g.fillStyle = '#131722'; g.fillRect(0, 0, out.width, out.height)
  cvs.forEach((c, i) => g.drawImage(c, (i % cols) * w, Math.floor(i / cols) * h))
  g.fillStyle = '#9ca3af'; g.font = '13px sans-serif'
  const bt = st.bt
  g.fillText(`BTC Replay Lab · BTCUSDT.P · ${bt ? new Date(bt.T + 8 * 3600_000).toISOString().slice(0, 16).replace('T', ' ') + ' 台北 · ' + (bt.mode === 'formal' ? '正式' : '練習') : ''} · ${st.ui.charts.slice(0, n).map((c) => c.tf).join(' / ')} · 模擬結果`, 8, out.height - 9)
  const blob: Blob | null = await new Promise((res) => out.toBlob(res, 'image/png'))
  if (!blob) return
  try { const r = await api.screenshot(blob); st.toast('ok', `截圖已儲存：${r.name}`, r.url) } catch (e) { st.toast('err', (e as Error).message) }
}

export default function App() {
  const s = useApp()
  useEffect(() => { void s.init().catch((e) => s.toast('err', `初始化失敗：${e.message}`)) // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement
      if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT')) return
      const st = useApp.getState()
      if (st.dialog) { if (e.key === 'Escape') useApp.setState({ dialog: null }); return }
      const tf = st.ui.charts[st.activeChart]?.tf
      const k = e.key.toLowerCase()
      const tools: Record<string, string> = { t: 'trend', h: 'hline', j: 'hray', v: 'vline', r: 'rect', f: 'fib' }
      if (e.code === 'Space') { e.preventDefault(); if (st.playing) st.pause(); else st.play() }
      else if (e.key === 'ArrowRight' && e.shiftKey) { e.preventDefault(); st.pause(); void st.advance({ minutes: 1 }) }
      else if (e.key === 'ArrowRight') { e.preventDefault(); st.pause(); void st.advance({ next_bar_tf: tf }) }
      else if (e.altKey && tools[k]) { e.preventDefault(); useApp.setState({ tool: tools[k] }) }
      else if (e.altKey && k === 's') { e.preventDefault(); void screenshot() }
      else if (e.key === 'Escape') useApp.setState({ tool: 'cursor', selected: null })
      else if ((e.key === 'Delete' || e.key === 'Backspace') && st.selected) { e.preventDefault(); void st.deleteDrawing(st.selected) }
      else if ((e.ctrlKey || e.metaKey) && k === 'z' && !e.shiftKey) { e.preventDefault(); void st.undoDraw() }
      else if ((e.ctrlKey || e.metaKey) && (k === 'y' || (k === 'z' && e.shiftKey))) { e.preventDefault(); void st.redoDraw() }
      else if ((e.ctrlKey || e.metaKey) && k === 'c' && st.selected) useApp.setState({ clipboard: st.bt?.drawings[st.selected] || null })
      else if ((e.ctrlKey || e.metaKey) && k === 'v' && st.clipboard) {
        const d = st.clipboard
        void st.putDrawing({ ...d, id: uid(), locked: false, points: d.points.map((p) => ({ ...p, p: p.p * 1.002 })), sl: d.sl != null ? d.sl * 1.002 : undefined })
      }
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [])
  const n = s.ui.layout
  return (
    <div className={`app ${s.ui.rightOpen ? '' : 'no-right'} ${s.ui.bottomOpen ? '' : 'no-bottom'}`} style={{ '--bottom-h': `${s.ui.bottomH || 200}px` } as React.CSSProperties}>
      <TopBar onShot={() => void screenshot()} />
      <LeftToolbar />
      <main className={`charts l${n}`}>
        <SelectionBar />
        {[...Array(n).keys()].map((i) => <ChartPane key={i} index={i} />)}
        {s.bt && s.lastStop?.reason === 'gap' && <div className="chart-banner err" data-testid="gap-banner">行情缺漏：已停在缺口前 {fmtT(s.lastStop.gap_from)}{s.lastStop.gap_to ? ` ～ ${fmtT(s.lastStop.gap_to)}` : ''}（台北）。不跳過、不補值。
          <button onClick={() => useApp.setState({ dialog: 'data' })}>前往修復</button></div>}
        {s.bt?.at_end && <div className="chart-banner" data-testid="end-banner">已到回測區間終點 {fmtT(s.bt.end_T)}，持倉、委託與未實現損益皆保留。
          <button onClick={() => void api.setEnd(s.bt!.id, s.bt!.end_T! + 86400_000).then((b) => useApp.setState({ bt: b, lastStop: null }))}>延長 1 天</button>
          <button onClick={() => void api.setEnd(s.bt!.id, null).then((b) => useApp.setState({ bt: b, lastStop: null }))}>取消終點</button></div>}
        {!s.bt && s.ready && <div className="welcome"><div className="welcome-card">
          <div className="welcome-logo">₿</div>
          <h2>BTC Replay Lab</h2><p>BTCUSDT 永續合約歷史回放與手動模擬交易練習</p>
          <div className="welcome-steps">
            <button onClick={() => useApp.setState({ dialog: 'data' })}><em>1</em><Icon name="database" size={20} /><b>下載行情資料</b><small>Binance 官方歷史 K 線</small></button>
            <button onClick={() => useApp.setState({ dialog: 'new' })}><em>2</em><Icon name="plus" size={20} /><b>建立回測</b><small>選擇起點、資金與槓桿</small></button>
            <button onClick={() => useApp.setState({ dialog: 'list' })}><em>3</em><Icon name="folder" size={20} /><b>開啟既有回測</b><small>接續上次的進度</small></button>
          </div></div></div>}
      </main>
      <ReplayBar />
      {s.ui.rightOpen ? <OrderPanel /> : null}
      <button className="toggle-right" title="收合 / 展開下單面板" onClick={() => s.setUi({ rightOpen: !s.ui.rightOpen })}><Icon name={s.ui.rightOpen ? 'chevRight' : 'chevLeft'} size={14} /></button>
      {s.ui.bottomOpen ? <BottomPanel /> : <button className="toggle-bottom" onClick={() => s.setUi({ bottomOpen: true })}><Icon name="chevUp" size={14} />持倉 / 委託 / 交易紀錄 / 日誌 / 物件清單</button>}
      <footer className="status">
        <span className="st-name">{s.bt ? <><i className={`st-dot ${s.playing ? 'live' : ''}`} />{`${s.bt.name} · ${s.bt.strategy?.strategy_name ?? ''} v${s.bt.strategy?.version ?? ''}`}</> : ''}</span>
        <span className="grow" />
        <span>模擬交易 · 不含資金費率 · 全倉強平為簡化模型 · 時間顯示 Asia/Taipei</span>
        <span>Charts by <a href="https://www.tradingview.com/" target="_blank" rel="noreferrer">TradingView</a> Lightweight Charts™</span>
      </footer>
      {s.dialog === 'data' && <DataDialog />}
      {s.dialog === 'new' && <NewBacktestDialog />}
      {s.dialog === 'list' && <BacktestsDialog />}
      {s.dialog === 'strategies' && <StrategiesDialog />}
      {s.dialog === 'report' && <ReportDialog />}
      {s.dialog === 'backup' && <BackupDialog />}
      {s.dialog === 'settings' && <SettingsDialog />}
      {s.dialog === 'seen' && <SeenDialog />}
      {s.dialog === 'rewind' && <RewindDialog />}
      {s.dialog === 'help' && <HelpDialog />}
      <div className="toasts">
        {s.toasts.map((t) => <div key={t.id} className={`toast ${t.kind}`} onClick={() => s.dropToast(t.id)}>{t.text}{t.href && <> <a href={t.href} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}>開啟</a></>}</div>)}
      </div>
    </div>
  )
}
