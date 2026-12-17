import { useState } from 'react'
import { fmtT, fmtWd, MIN, tfMs, validTf } from '../api'
import { SPEEDS, useApp } from '../store'
import { Icon } from './Icons'

const STD_TF = ['1m', '3m', '5m', '15m', '30m', '1H', '2H', '4H', '6H', '8H', '12H', '1D', '1W', '1M']
const open = (dialog: string) => () => useApp.setState({ dialog })

/** 頂部列：商品、週期、版面、指標與功能選單。 */
export function TopBar({ onShot }: { onShot: () => void }) {
  const s = useApp()
  const [custom, setCustom] = useState('')
  const curTf = s.ui.charts[s.activeChart]?.tf
  const applyTf = (raw: string, fav: boolean) => {
    const tf = validTf(raw)
    if (!tf) { s.toast('warn', '無效週期。格式例：7m、90m、3H、2D、1W、1M（自訂僅支援整數分鐘、小時、日）'); return }
    s.setChartTf(s.activeChart, tf)
    if (fav && !s.ui.favorites.includes(tf)) s.setUi({ favorites: [...s.ui.favorites, tf] })
    if (!STD_TF.includes(tf)) s.toast('info', `${tf} 為非標準週期，以 UTC 1970-01-01 為錨點切分，可能與外部圖表不同`)
    setCustom('')
  }
  const nav = (id: string, icon: string, label: string, dialog: string) => (
    <button className="tb-btn" data-testid={id} data-tip={label} onClick={open(dialog)}><Icon name={icon} /><span className="lbl">{label}</span></button>
  )
  return (
    <header className="topbar">
      <div className="brand"><span className="logo">₿</span><span className="brand-t">Replay Lab</span></div>
      <div className="sym" title="Binance USDⓈ-M BTCUSDT 永續合約（成交價 1m Klines）"><i className="sym-dot" />BTCUSDT.P<small>Binance 永續</small></div>
      <div className="grp tfs">
        {s.ui.favorites.map((tf) => (
          <button key={tf} className={tf === curTf ? 'on' : ''} data-testid={`tf-${tf}`} onClick={() => s.setChartTf(s.activeChart, tf)}>{tf}</button>
        ))}
        {curTf && !s.ui.favorites.includes(curTf) && <button className="on">{curTf}</button>}
        <input className="tf-in" placeholder="自訂" value={custom} title="自訂週期：整數分鐘(m)、小時(H)、日(D)。Enter 套用，Shift+Enter 加入收藏"
          onChange={(e) => setCustom(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') applyTf(custom, e.shiftKey) }} />
      </div>
      <div className="grp">
        {([1, 2, 4] as const).map((l) => (
          <button key={l} className={`ico ${s.ui.layout === l ? 'on' : ''}`} data-tip={`${l} 圖版面`} data-testid={`layout-${l}`} onClick={() => { s.setUi({ layout: l }); if (s.activeChart >= l) useApp.setState({ activeChart: 0 }) }}><Icon name={`layout${l}`} /></button>
        ))}
      </div>
      <div className="grp">
        <span className="grp-l"><Icon name="indicators" size={16} />指標</span>
        <button className={s.ui.showVolume ? 'on' : ''} data-testid="ind-vol" data-tip="顯示 / 隱藏成交量" onClick={() => s.setUi({ showVolume: !s.ui.showVolume })}>Vol</button>
        <button className={s.ui.rsi.show ? 'on' : ''} data-testid="ind-rsi" data-tip={`顯示 / 隱藏 RSI(${s.ui.rsi.period})`} onClick={() => s.setUi({ rsi: { ...s.ui.rsi, show: !s.ui.rsi.show } })}>RSI</button>
      </div>
      <span className="grow" />
      <div className="grp nav">
        {nav('btn-data', 'database', '資料', 'data')}
        {nav('btn-new', 'plus', '新回測', 'new')}
        {nav('btn-list', 'folder', '清單', 'list')}
        {nav('btn-strategies', 'strategy', '策略', 'strategies')}
        {nav('btn-report', 'report', '報表', 'report')}
        {nav('btn-backup', 'backup', '備份', 'backup')}
      </div>
      <div className="grp">
        <button className="ico" data-tip="設定" aria-label="設定" onClick={open('settings')}><Icon name="settings" /></button>
        <button className="ico" data-tip="截圖（Alt+S）" aria-label="截圖" onClick={onShot}><Icon name="camera" /></button>
        <button className="ico" data-tip="說明與快捷鍵" aria-label="說明與快捷鍵" onClick={open('help')}><Icon name="help" /></button>
      </div>
    </header>
  )
}

/** 回放控制列：固定在圖表下方，時間顯示在最右側。 */
export function ReplayBar() {
  const s = useApp()
  const bt = s.bt
  const [n, setN] = useState('30')
  const curTf = s.ui.charts[s.activeChart]?.tf
  const dis = !bt || s.busy && !s.playing
  const step = (m: number) => { s.pause(); void s.jump(m) }
  return (
    <div className="replay">
      <div className="rp-grp">
        {bt?.mode === 'practice' && <button className="ico" title="回退（僅練習模式）" disabled={!bt} onClick={() => useApp.setState({ dialog: 'rewind' })}><Icon name="rewind" /></button>}
        <button className={`play ${s.playing ? 'playing' : ''}`} data-testid="play" disabled={!bt} title="播放 / 暫停（Space）" onClick={() => (s.playing ? s.pause() : s.play())}><Icon name={s.playing ? 'pause' : 'play'} size={16} /></button>
        <select value={s.speed} title="播放速度" onChange={(e) => useApp.setState({ speed: Number(e.target.value) })}>
          {SPEEDS.map((sp, i) => <option key={i} value={i}>{sp.label}</option>)}
        </select>
      </div>
      <div className="rp-grp">
        <button className="nextbar" data-testid="next-bar" disabled={dis} title="Next Bar：推進到作用中圖的下一個收盤邊界（→）" onClick={() => { s.pause(); void s.advance({ next_bar_tf: curTf }) }}><Icon name="next" size={16} />Next Bar</button>
      </div>
      <div className="rp-grp steps">
        {[['+1m', 1], ['+5m', 5], ['+15m', 15], ['+1H', 60]].map(([l, m]) => (
          <button key={l} data-testid={`step-${m}`} disabled={dis} onClick={() => step(m as number)}>{l}</button>
        ))}
        <button disabled={dis} title="跳播一天（1440 分鐘，逐分鐘撮合）" onClick={() => step(1440)}>+1D</button>
        <span className="n-wrap">
          <input className="n-in" value={n} onChange={(e) => setN(e.target.value.replace(/\D/g, ''))} title="自訂整數分鐘" />
          <button disabled={dis || !Number(n)} title="推進自訂分鐘數（逐分鐘檢查訂單與提醒）" onClick={() => step(Number(n))}>+N 分</button>
        </span>
      </div>
      <span className="grow" />
      <div className="clock" data-testid="clock" data-t={bt?.T ?? ''}>
        {bt ? (<>
          <span className={`mode ${bt.mode}`}>{bt.mode === 'formal' ? '正式' : '練習'}</span>
          {s.playing && <i className="live" />}
          <b>{fmtT(bt.T)}</b><span className="wd">（{fmtWd(bt.T)}）台北</span>
          {curTf && tfMs(curTf) > MIN && bt.T % tfMs(curTf) !== 0 && curTf !== '1W' && curTf !== '1M' && <span className="dim"> · 當根已過 {Math.round((bt.T % tfMs(curTf)) / MIN)} 分</span>}
        </>) : <span className="dim">尚未開啟回測</span>}
      </div>
    </div>
  )
}
