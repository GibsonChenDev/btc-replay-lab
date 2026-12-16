import { useState } from 'react'
import { fmtT, fmtWd, MIN, tfMs, validTf } from '../api'
import { SPEEDS, useApp } from '../store'

export function TopBar({ onShot }: { onShot: () => void }) {
  const s = useApp()
  const bt = s.bt
  const [custom, setCustom] = useState('')
  const [n, setN] = useState('30')
  const curTf = s.ui.charts[s.activeChart]?.tf
  const dis = !bt || s.busy && !s.playing
  const applyTf = (raw: string, fav: boolean) => {
    const tf = validTf(raw)
    if (!tf) { s.toast('warn', '無效週期。格式例：7m、90m、3H、2D、1W、1M（自訂僅支援整數分鐘、小時、日）'); return }
    s.setChartTf(s.activeChart, tf)
    if (fav && !s.ui.favorites.includes(tf)) s.setUi({ favorites: [...s.ui.favorites, tf] })
    if (!['1m', '3m', '5m', '15m', '30m', '1H', '2H', '4H', '6H', '8H', '12H', '1D', '1W', '1M'].includes(tf)) s.toast('info', `${tf} 為非標準週期，以 UTC 1970-01-01 為錨點切分，可能與外部圖表不同`)
    setCustom('')
  }
  const step = (m: number) => { s.pause(); void s.jump(m) }
  return (
    <header className="topbar">
      <div className="brand">BTC Replay Lab</div>
      <div className="sym" title="Binance USDⓈ-M BTCUSDT 永續合約（成交價 1m Klines）">BTCUSDT.P</div>
      <div className="grp tfs">
        {s.ui.favorites.map((tf) => (
          <button key={tf} className={tf === curTf ? 'on' : ''} data-testid={`tf-${tf}`} onClick={() => s.setChartTf(s.activeChart, tf)}>{tf}</button>
        ))}
        <input className="tf-in" placeholder="自訂" value={custom} title="自訂週期：整數分鐘(m)、小時(H)、日(D)。Enter 套用，Shift+Enter 加入收藏"
          onChange={(e) => setCustom(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') applyTf(custom, e.shiftKey) }} />
      </div>
      <div className="grp">
        {([1, 2, 4] as const).map((l) => (
          <button key={l} className={s.ui.layout === l ? 'on' : ''} title={`${l} 圖`} data-testid={`layout-${l}`} onClick={() => { s.setUi({ layout: l }); if (s.activeChart >= l) useApp.setState({ activeChart: 0 }) }}>{l === 1 ? '▣' : l === 2 ? '◫' : '⊞'}</button>
        ))}
      </div>
      <div className="grp replay">
        {bt?.mode === 'practice' && <button title="回退（僅練習模式）" disabled={!bt} onClick={() => useApp.setState({ dialog: 'rewind' })}>⏪</button>}
        <button className="play" data-testid="play" disabled={!bt} title="播放 / 暫停（Space）" onClick={() => (s.playing ? s.pause() : s.play())}>{s.playing ? '⏸' : '▶'}</button>
        <select value={s.speed} title="播放速度" onChange={(e) => useApp.setState({ speed: Number(e.target.value) })}>
          {SPEEDS.map((sp, i) => <option key={i} value={i}>{sp.label}</option>)}
        </select>
        <button data-testid="next-bar" disabled={dis} title="Next Bar：推進到作用中圖的下一個收盤邊界（→）" onClick={() => { s.pause(); void s.advance({ next_bar_tf: curTf }) }}>Next Bar</button>
        {[['+1m', 1], ['+5m', 5], ['+15m', 15], ['+1H', 60]].map(([l, m]) => (
          <button key={l} data-testid={`step-${m}`} disabled={dis} onClick={() => step(m as number)}>{l}</button>
        ))}
        <input className="n-in" value={n} onChange={(e) => setN(e.target.value.replace(/\D/g, ''))} title="自訂整數分鐘" />
        <button disabled={dis || !Number(n)} title="推進自訂分鐘數（逐分鐘檢查訂單與提醒）" onClick={() => step(Number(n))}>+N 分</button>
        <button disabled={dis} title="跳播一天（1440 分鐘，逐分鐘撮合）" onClick={() => step(1440)}>+1D</button>
      </div>
      <div className="clock" data-testid="clock" data-t={bt?.T ?? ''}>
        {bt ? (<>
          <span className={`mode ${bt.mode}`}>{bt.mode === 'formal' ? '正式' : '練習'}</span>
          <b>{fmtT(bt.T)}</b>（{fmtWd(bt.T)}）台北
          {curTf && tfMs(curTf) > MIN && bt.T % tfMs(curTf) !== 0 && curTf !== '1W' && curTf !== '1M' && <span className="dim"> · 當根已過 {Math.round((bt.T % tfMs(curTf)) / MIN)} 分</span>}
        </>) : <span className="dim">尚未開啟回測</span>}
      </div>
      <div className="grp right">
        <button data-testid="btn-data" onClick={() => useApp.setState({ dialog: 'data' })}>資料</button>
        <button data-testid="btn-new" onClick={() => useApp.setState({ dialog: 'new' })}>新回測</button>
        <button onClick={() => useApp.setState({ dialog: 'list' })}>清單</button>
        <button onClick={() => useApp.setState({ dialog: 'strategies' })}>策略</button>
        <button data-testid="btn-report" onClick={() => useApp.setState({ dialog: 'report' })}>報表</button>
        <button onClick={() => useApp.setState({ dialog: 'backup' })}>備份</button>
        <button onClick={() => useApp.setState({ dialog: 'settings' })}>設定</button>
        <button title="截圖（Alt+S）" onClick={onShot}>📷</button>
        <button title="說明與快捷鍵" onClick={() => useApp.setState({ dialog: 'help' })}>?</button>
      </div>
    </header>
  )
}
