import { useEffect, useRef, useState } from 'react'
import {
  CandlestickSeries, HistogramSeries, LineSeries, LineStyle, createChart, createSeriesMarkers,
} from 'lightweight-charts'
import type { IChartApi, IPriceLine, ISeriesApi, ISeriesPrimitive, Logical, SeriesMarker, Time, UTCTimestamp } from 'lightweight-charts'
import { api, fmtN, fmtT, fmtWd, tfMs, TPE, uid } from '../api'
import type { Bar, Drawing, Pt } from '../api'
import { useApp } from '../store'
import { crossBus, probes, resetters, shooters } from './bus'
import { applyDrag, DEFAULT_STYLE, hitTest, render, TOOLS } from './drawings'
import type { Proj } from './drawings'
import { Icon } from '../components/Icons'

const UP = '#089981', DOWN = '#f23645'
const ct = (ms: number) => ((ms + TPE) / 1000) as UTCTimestamp

interface RT {
  chart: IChartApi | null
  candle: ISeriesApi<'Candlestick'> | null
  vol: ISeriesApi<'Histogram'> | null
  rsi: ISeriesApi<'Line'> | null
  bars: Bar[]
  hasMore: boolean
  loadingMore: boolean
  seq: number
  key: string
  tf: string
  ms: number
  draft: Drawing | null
  drag: { orig: Drawing; part: 'body' | number; from: Pt; preview: Drawing | null; moved: boolean } | null
  sess: any
  sessKey: string
  requestUpdate: (() => void) | null
  dataT: number
  rsiP: number | null
  rsiLive: boolean
  sessTimer: any
  lines: IPriceLine[]
  markers: ReturnType<typeof createSeriesMarkers<Time>> | null
}

function locate(bars: Bar[], t: number): number {
  let lo = 0, hi = bars.length - 1, ans = -1
  while (lo <= hi) {
    const mid = (lo + hi) >> 1
    if (bars[mid][0] <= t) { ans = mid; lo = mid + 1 } else hi = mid - 1
  }
  return ans
}

export function ChartPane({ index }: { index: number }) {
  const host = useRef<HTMLDivElement>(null)
  const rt = useRef<RT>({
    chart: null, candle: null, vol: null, rsi: null, bars: [], hasMore: false, loadingMore: false, seq: 0, key: '',
    tf: '1m', ms: 60000, draft: null, drag: null, sess: null, sessKey: '', requestUpdate: null, lines: [], markers: null, dataT: 0, rsiP: 14, rsiLive: true, sessTimer: null,
  }).current
  const btId = useApp((s) => s.bt?.id)
  const T = useApp((s) => s.bt?.T)
  const ver = useApp((s) => s.bt?.state_version)
  const tf = useApp((s) => s.ui.charts[index].tf)
  const rsiCfg = useApp((s) => s.ui.rsi)
  const showVol = useApp((s) => s.ui.showVolume)
  const active = useApp((s) => s.activeChart === index)
  const tool = useApp((s) => s.tool)
  const sessSettings = useApp((s) => s.settings)
  const [legend, setLegend] = useState<Bar | null>(null)
  const [menu, setMenu] = useState<{ x: number; y: number; price: number; hit: string | null } | null>(null)
  const [empty, setEmpty] = useState(false)
  const [, bump] = useState(0)
  rt.rsiP = rsiCfg.show ? rsiCfg.period : null; rt.rsiLive = rsiCfg.live

  // ------------------------------------------------------------ 座標投影
  const logicalOf = (t: number): number | null => {
    const b = rt.bars, n = b.length
    if (!n) return null
    const lastT = b[n - 1][0]
    if (t >= lastT) return n - 1 + Math.floor((t - lastT) / rt.ms)
    if (t < b[0][0]) return -Math.ceil((b[0][0] - t) / rt.ms)
    return locate(b, t) // 包含該時間的 K 線
  }
  const proj = (w: number, h: number): Proj => ({
    w, h, ms: rt.ms,
    x: (t) => { const l = logicalOf(t); return l == null || !rt.chart ? null : rt.chart.timeScale().logicalToCoordinate(l as Logical) },
    y: (p) => rt.candle?.priceToCoordinate(p) ?? null,
  })
  const paneSize = () => {
    const c = rt.chart!
    const s = c.paneSize(0)
    return { w: s.width, h: s.height }
  }
  const xToT = (x: number): number | null => {
    const b = rt.bars, n = b.length
    const l = rt.chart?.timeScale().coordinateToLogical(x)
    if (l == null || !n) return null
    const i = Math.round(l)
    if (i >= 0 && i < n) return b[i][0]
    if (i >= n) return b[n - 1][0] + (i - (n - 1)) * rt.ms
    return b[0][0] + i * rt.ms
  }
  const ptAt = (x: number, y: number, snap: boolean): Pt | null => {
    const t = xToT(x)
    let p = rt.candle?.coordinateToPrice(y) as number | null
    if (t == null || p == null) return null
    if (snap && useApp.getState().ui.magnet) {
      const i = locate(rt.bars, t)
      const bar = i >= 0 && rt.bars[i][0] === t ? rt.bars[i] : null
      if (bar) {
        let best = p, bd = 14
        for (const v of [bar[1], bar[2], bar[3], bar[4]]) {
          const yy = rt.candle!.priceToCoordinate(v)
          if (yy != null && Math.abs(yy - y) < bd) { bd = Math.abs(yy - y); best = v }
        }
        p = best
      }
    }
    return { t, p: Math.round(p * 100) / 100 }
  }

  // ------------------------------------------------------------ 繪製
  const paint = (c: CanvasRenderingContext2D, w: number, h: number, bg: boolean) => {
    const st = useApp.getState()
    const pr = proj(w, h)
    const curT = st.bt?.T ?? 0
    if (bg) {
      const disp = st.settings.session_display || {}
      if (rt.sess && rt.ms <= 3600_000) {
        for (const s of rt.sess.sessions as any[]) {
          const x0 = pr.x(s.start)
          if (x0 == null) continue
          c.save()
          if (s.type === 'open') {
            c.strokeStyle = s.color; c.globalAlpha = 0.8; c.setLineDash([2, 3])
            c.beginPath(); c.moveTo(x0, 0); c.lineTo(x0, h); c.stroke()
            c.setLineDash([]); c.fillStyle = s.color; c.font = '10px sans-serif'; c.fillText(s.name, x0 + 3, h - 6)
            c.restore(); continue
          }
          const x1 = pr.x(Math.min(s.end, curT)) ?? x0
          const half = rt.chart ? rt.chart.timeScale().options().barSpacing / 2 : 0
          const xl = x0 - half, xr = Math.max(x1 - half, xl + 1)
          if (disp.background) { c.globalAlpha = s.opacity ?? 0.07; c.fillStyle = s.color; c.fillRect(xl, 0, xr - xl, h) }
          c.globalAlpha = 0.9; c.strokeStyle = s.color; c.fillStyle = s.color; c.font = '10px sans-serif'
          if (xr - xl > 34) c.fillText(s.name, xl + 3, 11)
          const yh = s.high != null ? pr.y(s.high) : null, yl = s.low != null ? pr.y(s.low) : null
          if (disp.box && yh != null && yl != null) { c.setLineDash(s.closed ? [] : [3, 3]); c.strokeRect(xl, yh, xr - xl, yl - yh) }
          if (disp.open_close_lines) {
            c.setLineDash([4, 3]); c.beginPath(); c.moveTo(xl, 0); c.lineTo(xl, h)
            if (s.closed) { c.moveTo(xr, 0); c.lineTo(xr, h) }
            c.stroke()
          }
          const yo = s.open != null ? pr.y(s.open) : null
          if (disp.open_price_line && yo != null) { c.setLineDash([1, 3]); c.beginPath(); c.moveTo(xl, yo); c.lineTo(xr, yo); c.stroke() }
          if (disp.hl_extend && st.settings.levels?.session_hl !== false && s.closed && yh != null && yl != null) {
            c.setLineDash([5, 3]); c.globalAlpha = 0.75
            const eh = pr.x(s.ext_high_end), el = pr.x(s.ext_low_end)
            if (eh != null && eh > xr) { c.beginPath(); c.moveTo(xr, yh); c.lineTo(eh, yh); c.stroke() }
            if (el != null && el > xr) { c.beginPath(); c.moveTo(xr, yl); c.lineTo(el, yl); c.stroke() }
          }
          c.restore()
        }
      }
      return
    }
    // 關鍵價位（PDH/PDL、PWH/PWL、Daily / Weekly Open）
    const lv = st.settings.levels || {}
    if (rt.sess?.levels) {
      const seg = (a: number, b: number, price: number | null, label: string, color: string) => {
        if (price == null) return
        const x0 = pr.x(a), x1 = pr.x(Math.min(b, curT)), y = pr.y(price)
        if (x0 == null || x1 == null || y == null || x1 <= x0) return
        c.save(); c.strokeStyle = color; c.fillStyle = color; c.globalAlpha = 0.85; c.setLineDash([6, 3]); c.lineWidth = 1
        c.beginPath(); c.moveTo(x0, y); c.lineTo(x1, y); c.stroke()
        c.font = '10px sans-serif'; c.fillText(label, Math.max(x0 + 2, Math.min(x1 - 30, w - 34)), y - 3); c.restore()
      }
      if (rt.ms < 86400_000) for (const d of (rt.sess.levels.days as any[]).slice(rt.ms <= 15 * 60_000 ? -2 : -1)) {
        if (lv.pdh_pdl) { seg(d.start, d.end, d.prev_high, 'PDH', '#60a5fa'); seg(d.start, d.end, d.prev_low, 'PDL', '#60a5fa') }
        if (lv.daily_open) seg(d.start, d.end, d.open, 'D Open', '#9ca3af')
      }
      if (rt.ms < 7 * 86400_000) for (const d of (rt.sess.levels.weeks as any[]).slice(-1)) {
        if (lv.pwh_pwl) { seg(d.start, d.end, d.prev_high, 'PWH', '#f472b6'); seg(d.start, d.end, d.prev_low, 'PWL', '#f472b6') }
        if (lv.weekly_open) seg(d.start, d.end, d.open, 'W Open', '#d1d5db')
      }
    }
    const ds = st.bt?.drawings || {}
    const dragId = rt.drag?.preview ? rt.drag.orig.id : null
    for (const d of Object.values(ds)) {
      if (d.id === dragId) continue
      render(c, d, pr, st.selected === d.id)
    }
    if (rt.drag?.preview) render(c, rt.drag.preview, pr, true)
    if (rt.draft) render(c, rt.draft, pr, true)
  }

  // ------------------------------------------------------------ 建立圖表
  useEffect(() => {
    const el = host.current!
    const chart = createChart(el, {
      autoSize: true,
      layout: {
        background: { color: '#131722' }, textColor: '#b2b5be', fontSize: 11, attributionLogo: true,
        fontFamily: '-apple-system, "Segoe UI", "Microsoft JhengHei UI", "Microsoft JhengHei", "PingFang TC", "Noto Sans TC", sans-serif',
        panes: { separatorColor: '#2a2e39', separatorHoverColor: 'rgba(41,98,255,0.25)' },
      },
      grid: { vertLines: { color: 'rgba(42,46,57,0.45)' }, horzLines: { color: 'rgba(42,46,57,0.45)' } },
      crosshair: {
        mode: 0,
        vertLine: { color: '#9598a1', width: 1, style: LineStyle.Dashed, labelBackgroundColor: '#363a45' },
        horzLine: { color: '#9598a1', width: 1, style: LineStyle.Dashed, labelBackgroundColor: '#363a45' },
      },
      rightPriceScale: { borderColor: '#2a2e39', scaleMargins: { top: 0.08, bottom: 0.2 } },
      timeScale: { borderColor: '#2a2e39', timeVisible: true, secondsVisible: false, rightOffset: 12, minBarSpacing: 1, shiftVisibleRangeOnNewBar: true },
      localization: {
        locale: 'zh-TW',
        timeFormatter: (t: Time) => { const ms = (t as number) * 1000 - TPE; return `${fmtT(ms)}（${fmtWd(ms)}）` },
      },
    })
    const candle = chart.addSeries(CandlestickSeries, {
      upColor: UP, downColor: DOWN, borderUpColor: UP, borderDownColor: DOWN, wickUpColor: UP, wickDownColor: DOWN,
      priceFormat: { type: 'price', precision: 1, minMove: 0.1 }, lastValueVisible: true, priceLineVisible: true,
    })
    rt.chart = chart; rt.candle = candle
    rt.markers = createSeriesMarkers(candle, [])
    const view = {
      zOrder: () => 'top' as const,
      renderer: () => ({
        draw: (target: any) => target.useMediaCoordinateSpace((s: any) => paint(s.context, s.mediaSize.width, s.mediaSize.height, false)),
        drawBackground: (target: any) => target.useMediaCoordinateSpace((s: any) => paint(s.context, s.mediaSize.width, s.mediaSize.height, true)),
      }),
    }
    const views = [view]
    const prim: ISeriesPrimitive<Time> = {
      attached: (p) => { rt.requestUpdate = p.requestUpdate },
      detached: () => { rt.requestUpdate = null },
      paneViews: () => views,
    }
    candle.attachPrimitive(prim)

    chart.timeScale().subscribeVisibleLogicalRangeChange((r) => {
      if (r && r.from < 25 && rt.hasMore && !rt.loadingMore && rt.bars.length) void loadMore()
      scheduleSessions()
    })
    chart.subscribeCrosshairMove((p) => {
      if (p.time == null || !p.point) {
        setLegend(null)
        if (p.sourceEvent) crossBus.emit({ from: index, t: null, price: null })
        return
      }
      const t = (p.time as number) * 1000 - TPE
      const i = locate(rt.bars, t)
      if (i >= 0) setLegend(rt.bars[i])
      if (p.sourceEvent) crossBus.emit({ from: index, t, price: candle.coordinateToPrice(p.point.y) })
    })
    const off = crossBus.on((c) => {
      if (c.from === index || !rt.chart || !rt.candle) return
      if (c.t == null || c.price == null) { rt.chart.clearCrosshairPosition(); return }
      const i = locate(rt.bars, c.t)
      if (i < 0) { rt.chart.clearCrosshairPosition(); return }
      rt.chart.setCrosshairPosition(c.price, ct(rt.bars[i][0]), rt.candle)
    })
    const unsub = useApp.subscribe(() => rt.requestUpdate?.())
    shooters.set(index, () => rt.chart?.takeScreenshot() ?? null)
    resetters.set(index, () => resetView())
    probes.set(index, { project: (t, p) => { const z = paneSize(); const pr = proj(z.w, z.h); return { x: pr.x(t), y: pr.y(p) } }, bars: () => rt.bars })
    return () => {
      off(); unsub(); shooters.delete(index); resetters.delete(index); probes.delete(index)
      chart.remove(); rt.chart = null; rt.candle = null; rt.vol = null; rt.rsi = null
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // ------------------------------------------------------------ 副圖：Volume / RSI
  useEffect(() => {
    const chart = rt.chart
    if (!chart) return
    if (showVol && !rt.vol) {
      rt.vol = chart.addSeries(HistogramSeries, { priceFormat: { type: 'volume' }, priceScaleId: 'vol', lastValueVisible: false, priceLineVisible: false })
      chart.priceScale('vol').applyOptions({ scaleMargins: { top: 0.84, bottom: 0 } })
    } else if (!showVol && rt.vol) { chart.removeSeries(rt.vol); rt.vol = null }
    chart.priceScale('right').applyOptions({ scaleMargins: { top: 0.08, bottom: showVol ? 0.2 : 0.06 } })
    if (rsiCfg.show && !rt.rsi) {
      rt.rsi = chart.addSeries(LineSeries, { color: '#7e57c2', lineWidth: 1, priceLineVisible: false, lastValueVisible: true, priceFormat: { type: 'price', precision: 2, minMove: 0.01 } }, 1)
      rt.rsi.createPriceLine({ price: 70, color: '#4b5563', lineStyle: LineStyle.Dashed, lineWidth: 1, axisLabelVisible: false })
      rt.rsi.createPriceLine({ price: 30, color: '#4b5563', lineStyle: LineStyle.Dashed, lineWidth: 1, axisLabelVisible: false })
      const panes = chart.panes()
      if (panes[1]) { panes[0].setStretchFactor(4); panes[1].setStretchFactor(1) }
    } else if (!rsiCfg.show && rt.rsi) { chart.removeSeries(rt.rsi); rt.rsi = null }
    setAll()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [showVol, rsiCfg.show])

  // ------------------------------------------------------------ 資料
  const cd = (b: Bar) => b[7]
    ? { time: ct(b[0]), open: b[1], high: b[2], low: b[3], close: b[4], borderColor: '#f59e0b', wickColor: '#f59e0b' }
    : { time: ct(b[0]), open: b[1], high: b[2], low: b[3], close: b[4] }
  const vd = (b: Bar) => ({ time: ct(b[0]), value: b[5], color: b[4] >= b[1] ? 'rgba(8,153,129,0.45)' : 'rgba(242,54,69,0.45)' })
  const rd = (b: Bar) => (b[6] == null ? { time: ct(b[0]) } : { time: ct(b[0]), value: b[6] })
  function setAll() {
    if (!rt.candle) return
    rt.candle.setData(rt.bars.map(cd))
    rt.vol?.setData(rt.bars.map(vd))
    rt.rsi?.setData(rt.bars.map(rd))
    updateMarkers()
  }
  function resetView() {
    const n = rt.bars.length
    rt.chart?.timeScale().setVisibleLogicalRange({ from: n - 130, to: n + 12 })
    rt.chart?.priceScale('right').applyOptions({ autoScale: true })
  }
  const opts = () => ({ rsi: rt.rsiP, rsiLive: rt.rsiLive })
  const fresh = (id: string, key: string, seq: number, resT: number) => {
    const bt = useApp.getState().bt
    // 丟棄舊請求：回測、週期、序號或 T 任一不符即忽略
    return !!bt && bt.id === id && rt.key === key && rt.seq === seq && bt.T === resT
  }
  async function reload(id: string, key: string) {
    const seq = ++rt.seq
    try {
      const r = await api.klines(id, rt.tf, { limit: 300, ...opts() })
      if (!fresh(id, key, seq, r.T)) return
      rt.bars = r.bars; rt.hasMore = r.has_more; rt.dataT = r.T
      setEmpty(r.bars.length === 0)
      setAll(); resetView(); scheduleSessions(true); bump((x) => x + 1)
    } catch (e) { useApp.getState().toast('err', `圖表載入失敗：${(e as Error).message}`) }
  }
  async function tail(id: string, key: string, toT: number) {
    const seq = ++rt.seq
    // 以「目前圖上資料所對應的 T」為起點計算要補的根數，避免中途被丟棄的回應造成缺根
    const need = Math.min(1500, Math.ceil((toT - rt.dataT) / rt.ms) + 3)
    try {
      const r = await api.klines(id, rt.tf, { limit: need, ...opts() })
      if (!fresh(id, key, seq, r.T) || !r.bars.length) return
      const first = r.bars[0][0]
      const keep = rt.bars.filter((b) => b[0] < first)
      const old = rt.bars
      rt.dataT = r.T
      if (keep.length && need >= 1500 && first - keep[keep.length - 1][0] > rt.ms * 1.5) {
        rt.bars = r.bars; rt.hasMore = true; setAll(); resetView(); bump((x) => x + 1); return
      }
      rt.bars = keep.concat(r.bars)
      const added = rt.bars.length - old.length
      if (old.length && added >= 0 && added <= 3) {
        // 小幅推進：只更新尾端
        for (const b of rt.bars.slice(Math.max(0, old.length - 1))) { rt.candle!.update(cd(b)); rt.vol?.update(vd(b)); rt.rsi?.update(rd(b)) }
        updateMarkers()
      } else setAll()
      scheduleSessions(); bump((x) => x + 1)
    } catch { /* 下一次推進會再同步 */ }
  }
  async function loadMore() {
    const bt = useApp.getState().bt
    if (!bt || !rt.bars.length) return
    rt.loadingMore = true
    const key = rt.key, seq = rt.seq
    try {
      const r = await api.klines(bt.id, rt.tf, { before: rt.bars[0][0], limit: 300, ...opts() })
      if (!fresh(bt.id, key, seq, r.T)) return
      rt.hasMore = r.has_more && r.bars.length > 0
      if (r.bars.length) { rt.bars = r.bars.filter((b) => b[0] < rt.bars[0][0]).concat(rt.bars); setAll() }
      else if (!r.has_more) useApp.getState().toast('info', '已到最早的有效歷史，之前沒有資料（上市前不補造）')
    } catch { /* 忽略 */ } finally { rt.loadingMore = false }
  }
  function scheduleSessions(now = false) {
    clearTimeout(rt.sessTimer)
    rt.sessTimer = setTimeout(async () => {
      const bt = useApp.getState().bt
      if (!bt || !rt.bars.length || !rt.chart) return
      const vr = rt.chart.timeScale().getVisibleLogicalRange()
      const i0 = Math.max(0, Math.min(rt.bars.length - 1, Math.floor(vr?.from ?? 0)))
      const start = Math.max(rt.bars[i0][0], bt.T - 14 * 86400_000) - 2 * 86400_000
      const k = `${bt.id}|${bt.T}|${Math.floor(start / 3600_000)}|${rt.tf}`
      if (k === rt.sessKey || rt.ms >= 7 * 86400_000) return
      rt.sessKey = k
      try {
        const r = await api.sessions(bt.id, start, bt.T)
        if (useApp.getState().bt?.T === r.T && rt.sessKey === k) { rt.sess = r; rt.requestUpdate?.() }
      } catch { /* 忽略 */ }
    }, now ? 0 : 250)
  }

  const prevT = useRef<number | null>(null)
  useEffect(() => {
    if (!btId || T == null) { rt.bars = []; setAll(); return }
    const key = `${btId}|${tf}|${rsiCfg.show ? rsiCfg.period : 0}|${rsiCfg.live}`
    rt.tf = tf; rt.ms = tfMs(tf)
    if (rt.key !== key || prevT.current == null || T < prevT.current || !rt.bars.length) {
      rt.key = key; rt.sess = null; rt.sessKey = ''
      void reload(btId, key)
    } else if (T > prevT.current) void tail(btId, key, T)
    prevT.current = T
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [btId, T, tf, rsiCfg.period, rsiCfg.live, rsiCfg.show])

  useEffect(() => { rt.sessKey = ''; scheduleSessions(true) // 時段設定變更
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessSettings.sessions, sessSettings.session_display])

  // ------------------------------------------------------------ 委託線 / 成交標記
  function updateMarkers() {
    const bt = useApp.getState().bt
    if (!rt.markers || !bt) return
    const ms: SeriesMarker<Time>[] = []
    const at = (t: number) => { const i = locate(rt.bars, t); return i >= 0 ? ct(rt.bars[i][0]) : null }
    for (const tr of bt.trades) {
      const te = at(tr.entry_T)
      if (te != null) ms.push({ time: te, position: tr.side === 'long' ? 'belowBar' : 'aboveBar', color: tr.side === 'long' ? UP : DOWN, shape: tr.side === 'long' ? 'arrowUp' : 'arrowDown', text: tr.side === 'long' ? 'L' : 'S' })
      for (const ex of tr.exits) {
        const tx = at(ex.minute)
        if (tx != null) ms.push({ time: tx, position: tr.side === 'long' ? 'aboveBar' : 'belowBar', color: '#e5e7eb', shape: 'circle', text: ex.reason === 'manual' ? '平' : ex.reason === 'liquidation' ? '強平' : ex.reason.toUpperCase() })
      }
    }
    ms.sort((a, b) => (a.time as number) - (b.time as number))
    rt.markers.setMarkers(ms)
  }
  useEffect(() => {
    const c = rt.candle
    if (!c) return
    rt.lines.forEach((l) => c.removePriceLine(l)); rt.lines = []
    const bt = useApp.getState().bt
    if (!bt) return
    const add = (price: string | null, color: string, title: string, style = LineStyle.Solid) => {
      if (price == null) return
      rt.lines.push(c.createPriceLine({ price: Number(price), color, lineWidth: 1, lineStyle: style, axisLabelVisible: true, title }))
    }
    if (bt.position) {
      add(bt.position.entry_price, '#9ca3af', `${bt.position.side === 'long' ? 'Long' : 'Short'} ${bt.position.qty}`)
      add(bt.position.sl, DOWN, 'SL'); add(bt.position.tp, UP, 'TP')
      add(bt.liq_price ?? null, '#f59e0b', '強平', LineStyle.Dashed)
    }
    if (bt.entry_order) {
      const o = bt.entry_order
      if (o.limit) add(o.limit, '#f59e0b', `Limit ${o.side === 'long' ? 'Buy' : 'Sell'} ${o.qty}`, LineStyle.Dashed)
      add(o.sl, DOWN, 'SL（待進場）', LineStyle.Dotted); add(o.tp, UP, 'TP（待進場）', LineStyle.Dotted)
    }
    for (const a of bt.alerts) if (a.triggered_T == null) add(a.price, '#eab308', a.kind === 'alert' ? '提醒' : '暫停價', LineStyle.SparseDotted)
    updateMarkers()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [btId, ver])

  // ------------------------------------------------------------ 滑鼠：繪圖與拖曳
  useEffect(() => {
    const el = host.current!
    const local = (e: MouseEvent) => { const r = el.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top } }
    const inPane = (x: number, y: number) => { if (!rt.chart) return false; const s = paneSize(); return x >= 0 && y >= 0 && x <= s.w && y <= s.h }
    const findHit = (x: number, y: number) => {
      const st = useApp.getState()
      const s = paneSize(), pr = proj(s.w, s.h)
      const list = Object.values(st.bt?.drawings || {})
      const sel = list.find((d) => d.id === st.selected)
      if (sel) { const h = hitTest(sel, pr, x, y, true); if (h) return { d: sel, part: h.part } }
      for (const d of list.reverse()) { const h = hitTest(d, pr, x, y, false); if (h) return { d, part: h.part } }
      return null
    }
    const finalize = (d: Drawing) => {
      rt.draft = null
      const st = useApp.getState()
      void st.putDrawing(d)
      useApp.setState({ tool: 'cursor', selected: d.id })
    }
    const down = (e: MouseEvent) => {
      if (e.button !== 0) return
      setMenu(null)
      const { x, y } = local(e)
      if (!inPane(x, y)) return
      const st = useApp.getState()
      if (st.activeChart !== index) useApp.setState({ activeChart: index })
      if (!st.bt) return
      if (st.tool !== 'cursor') {
        e.stopPropagation(); e.preventDefault()
        const pt = ptAt(x, y, true)
        if (!pt) return
        if (rt.draft) { rt.draft.points[1] = pt; finalize(rt.draft); return }
        const def = TOOLS.find((t) => t.id === st.tool)!
        const style = { ...DEFAULT_STYLE[st.tool], ...(st.ui.styles[st.tool] || {}) }
        const d: Drawing = { id: uid(), type: st.tool, points: [pt], color: '#2962ff', width: 1, ...style } as Drawing
        if (st.tool === 'text') d.text = st.ui.texts[0] || '文字'
        if (st.tool === 'long' || st.tool === 'short') {
          const k = st.tool === 'long' ? 1 : -1
          d.points = [pt, { t: pt.t + 20 * rt.ms, p: Math.round(pt.p * (1 + 0.01 * k) * 10) / 10 }]
          d.sl = Math.round(pt.p * (1 - 0.005 * k) * 10) / 10
          finalize(d); return
        }
        if (def.pts === 1) { finalize(d); return }
        d.points = [pt, { ...pt }]
        rt.draft = d; rt.requestUpdate?.()
        return
      }
      const hit = findHit(x, y)
      if (!hit) { if (st.selected) useApp.setState({ selected: null }); return }
      e.stopPropagation(); e.preventDefault()
      useApp.setState({ selected: hit.d.id })
      if (hit.d.locked) return
      const from = ptAt(x, y, false)
      if (!from) return
      rt.drag = { orig: hit.d, part: hit.part, from, preview: null, moved: false }
      const mv = (ev: MouseEvent) => {
        if (!rt.drag) return
        const p = local(ev)
        const to = ptAt(p.x, p.y, rt.drag.part !== 'body')
        if (!to) return
        rt.drag.moved = true
        rt.drag.preview = applyDrag(rt.drag.orig, rt.drag.part, rt.drag.from, to)
        rt.requestUpdate?.()
      }
      const up = () => {
        window.removeEventListener('mousemove', mv, true); window.removeEventListener('mouseup', up, true)
        const dg = rt.drag; rt.drag = null
        if (dg?.moved && dg.preview) void useApp.getState().putDrawing(dg.preview)
        rt.requestUpdate?.()
      }
      window.addEventListener('mousemove', mv, true); window.addEventListener('mouseup', up, true)
    }
    const move = (e: MouseEvent) => {
      const { x, y } = local(e)
      if (rt.draft) {
        const pt = ptAt(x, y, true)
        if (pt) { rt.draft.points[1] = pt; rt.requestUpdate?.() }
        return
      }
      if (rt.drag || !rt.chart) return
      const st = useApp.getState()
      el.style.cursor = st.tool !== 'cursor' ? 'crosshair' : inPane(x, y) && findHit(x, y) ? 'pointer' : ''
    }
    const ctx = (e: MouseEvent) => {
      e.preventDefault()
      const { x, y } = local(e)
      if (!inPane(x, y) || !rt.candle) return
      if (rt.draft) { rt.draft = null; rt.requestUpdate?.(); return }
      const price = rt.candle.coordinateToPrice(y) as number | null
      if (price == null) return
      const hit = findHit(x, y)
      if (hit) useApp.setState({ selected: hit.d.id })
      useApp.setState({ activeChart: index })
      setMenu({ x, y, price: Math.round(price * 10) / 10, hit: hit?.d.id ?? null })
    }
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape' && rt.draft) { rt.draft = null; rt.requestUpdate?.() } }
    el.addEventListener('mousedown', down, true)
    el.addEventListener('mousemove', move)
    el.addEventListener('contextmenu', ctx)
    window.addEventListener('keydown', key)
    return () => {
      el.removeEventListener('mousedown', down, true); el.removeEventListener('mousemove', move)
      el.removeEventListener('contextmenu', ctx); window.removeEventListener('keydown', key)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  useEffect(() => { if (tool === 'cursor' && rt.draft) { rt.draft = null; rt.requestUpdate?.() } }, [tool, rt])

  const lg = legend || rt.bars[rt.bars.length - 1] || null
  const st = useApp.getState()
  const act = (f: () => void) => () => { setMenu(null); f() }
  const hitD = menu?.hit ? st.bt?.drawings[menu.hit] : null
  return (
    <div className={`pane ${active ? 'active' : ''}`} data-testid={`chart-${index}`} data-tf={tf}>
      <div className="legend">
        <div className="lg-row">
          <b className="lg-sym">BTCUSDT.P</b><span className="tf">{tf}</span>
          {lg && (<>
            <span className={`ohlc ${lg[4] >= lg[1] ? 'up' : 'down'}`}>
              <u>開</u><i>{fmtN(lg[1], 1)}</i><u>高</u><i>{fmtN(lg[2], 1)}</i><u>低</u><i>{fmtN(lg[3], 1)}</i><u>收</u><i data-testid={`close-${index}`}>{fmtN(lg[4], 1)}</i>
              <i className="chg">{lg[4] >= lg[1] ? '+' : '−'}{fmtN(Math.abs(lg[4] - lg[1]), 1)}（{lg[4] >= lg[1] ? '+' : '−'}{lg[1] ? (Math.abs(lg[4] / lg[1] - 1) * 100).toFixed(2) : '0.00'}%）</i>
            </span>
            {lg[7] ? <span className="warn">⚠ 此 K 含缺漏分鐘</span> : null}
          </>)}
        </div>
        {lg && (showVol || rsiCfg.show) && (
          <div className="lg-row sub">
            {showVol && <span className="vol"><u>Vol</u><i>{fmtN(lg[5], 0)}</i></span>}
            {rsiCfg.show && <span className="rsi"><u>RSI {rsiCfg.period}</u><i data-testid={`rsi-${index}`}>{lg[6] == null ? '—' : lg[6].toFixed(2)}</i></span>}
          </div>
        )}
      </div>
      <button className="to-latest" title="回到最新 K 線" onClick={() => rt.chart?.timeScale().scrollToRealTime()}><Icon name="toEnd" size={16} /></button>
      {empty && <div className="empty">此時間點之前沒有可用行情</div>}
      <div className="chart-host" ref={host} />
      {menu && (
        <div className="ctx" style={{ left: Math.min(menu.x, (host.current?.clientWidth || 400) - 230), top: Math.max(4, Math.min(menu.y, (host.current?.clientHeight || 400) - (hitD ? 420 : 215))) }} onMouseLeave={() => setMenu(null)}>
          <div className="ctx-h">{fmtN(menu.price, 1)}</div>
          <button onClick={act(() => void st.op('add_alert', { price: String(menu.price), kind: 'alert' }))}><Icon name="bell" size={16} />在此價位新增價格提醒</button>
          <button onClick={act(() => void st.op('add_alert', { price: String(menu.price), kind: 'stop_price' }))}><Icon name="pauseAt" size={16} />播放到此價位時暫停</button>
          <button onClick={act(() => useApp.setState({ orderPrefill: { limit: String(menu.price), n: Date.now() } }))}><Icon name="pencil" size={16} />以此價位預填限價單（不送出）</button>
          <button onClick={act(() => void st.putDrawing({ id: uid(), type: 'hline', points: [{ t: st.bt?.T ?? 0, p: menu.price }], ...(DEFAULT_STYLE.hline as any), ...(st.ui.styles.hline || {}) }))}><Icon name="hline" size={16} />在此畫水平線</button>
          {hitD && (<>
            <hr />
            {(hitD.type === 'long' || hitD.type === 'short') && <button onClick={act(() => useApp.setState({ orderPrefill: { side: hitD.type as any, limit: String(hitD.points[0].p), sl: String(hitD.sl), tp: String(hitD.points[1].p), n: Date.now() } }))}><Icon name="pencil" size={16} />以此風報比預填下單面板（不送出）</button>}
            {(hitD.type === 'rect' || hitD.type === 'fib') && <button onClick={act(() => void st.putDrawing({ ...hitD, extend: !hitD.extend }))}><Icon name="extend" size={16} />{hitD.extend ? '取消向右延伸（使用固定右邊界）' : '向右延伸到最右邊'}</button>}
            <button onClick={act(() => void st.putDrawing({ ...hitD, locked: !hitD.locked }))}><Icon name={hitD.locked ? 'unlock' : 'lock'} size={16} />{hitD.locked ? '解除鎖定' : '鎖定'}</button>
            <button onClick={act(() => void st.putDrawing({ ...hitD, hidden: true }))}><Icon name="eyeOff" size={16} />隱藏</button>
            <button onClick={act(() => void st.putDrawing({ ...hitD, id: uid(), locked: false, points: hitD.points.map((p) => ({ t: p.t + 5 * rt.ms, p: p.p })) }))}><Icon name="copy" size={16} />複製</button>
            <button className="danger" onClick={act(() => void st.deleteDrawing(hitD.id))}><Icon name="trash" size={16} />刪除</button>
          </>)}
          <hr />
          <button onClick={act(() => resetView())}><Icon name="reset" size={16} />重設圖表檢視</button>
        </div>
      )}
    </div>
  )
}
