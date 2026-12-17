// 繪圖物件：以「原始 UTC 時間 + 價格」存錨點，切換週期只改投影，不回寫取整後座標。
import type { Drawing, Pt } from '../api'

export interface Proj {
  x(t: number): number | null
  y(p: number): number | null
  w: number
  h: number
  /** 目前圖表週期的毫秒數（用於量測標籤的根數） */
  ms?: number
}
export const TOOLS: { id: string; label: string; icon: string; pts: number; key?: string }[] = [
  { id: 'cursor', label: '游標', icon: '⌖', pts: 0, key: 'Esc' },
  { id: 'trend', label: '趨勢線', icon: '╱', pts: 2, key: 'Alt+T' },
  { id: 'ray', label: '射線', icon: '↗', pts: 2 },
  { id: 'hline', label: '水平線', icon: '─', pts: 1, key: 'Alt+H' },
  { id: 'hray', label: '水平射線', icon: '⟼', pts: 1, key: 'Alt+J' },
  { id: 'vline', label: '垂直線', icon: '│', pts: 1, key: 'Alt+V' },
  { id: 'rect', label: '矩形（OB / FVG，可選向右延伸）', icon: '▭', pts: 2, key: 'Alt+R' },
  { id: 'text', label: '文字標註', icon: 'T', pts: 1 },
  { id: 'fib', label: 'Fibonacci Retracement', icon: '≡', pts: 2, key: 'Alt+F' },
  { id: 'long', label: 'Long Position（風報比，不送單）', icon: '⇧', pts: 1 },
  { id: 'short', label: 'Short Position（風報比，不送單）', icon: '⇩', pts: 1 },
]
export const DEFAULT_STYLE: Record<string, Partial<Drawing>> = {
  trend: { color: '#2962ff', width: 2 },
  ray: { color: '#2962ff', width: 2 },
  hline: { color: '#f59e0b', width: 1 },
  hray: { color: '#f59e0b', width: 1 },
  vline: { color: '#9ca3af', width: 1, dash: true },
  rect: { color: '#a855f7', width: 1, fill: 'rgba(168,85,247,0.18)', extend: false },
  text: { color: '#e5e7eb', width: 1, fontSize: 13 },
  fib: { color: '#eab308', width: 1 },
  long: { color: '#089981', width: 1 },
  short: { color: '#f23645', width: 1 },
}
export const FIB = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1]
export const typeLabel = (t: string) => TOOLS.find((x) => x.id === t)?.label.split('（')[0] || t

const dist = (x1: number, y1: number, x2: number, y2: number) => Math.hypot(x1 - x2, y1 - y2)
function segDist(px: number, py: number, x1: number, y1: number, x2: number, y2: number): number {
  const dx = x2 - x1, dy = y2 - y1
  const l2 = dx * dx + dy * dy
  if (l2 === 0) return dist(px, py, x1, y1)
  const t = Math.max(0, Math.min(1, ((px - x1) * dx + (py - y1) * dy) / l2))
  return dist(px, py, x1 + t * dx, y1 + t * dy)
}
function extendRay(x1: number, y1: number, x2: number, y2: number, w: number, h: number): [number, number] {
  const dx = x2 - x1, dy = y2 - y1
  if (dx === 0 && dy === 0) return [x2, y2]
  const k = Math.max(w, h) * 4 / Math.max(Math.abs(dx), Math.abs(dy), 0.001)
  return [x1 + dx * k, y1 + dy * k]
}
const fmtP = (p: number) => p.toFixed(p >= 1000 ? 1 : 2)

interface Geo { xs: (number | null)[]; ys: (number | null)[] }
function geo(d: Drawing, pr: Proj): Geo {
  return { xs: d.points.map((p) => pr.x(p.t)), ys: d.points.map((p) => pr.y(p.p)) }
}

/** 控制點（像素）。index 對應拖曳時要改的部位。 */
export function handles(d: Drawing, pr: Proj): { x: number; y: number; i: number }[] {
  const g = geo(d, pr)
  const out: { x: number; y: number; i: number }[] = []
  const ok = (v: number | null): v is number => v != null
  if (d.type === 'hline') { if (ok(g.ys[0])) out.push({ x: pr.w - 60, y: g.ys[0], i: 0 }); return out }
  if (d.type === 'vline') { if (ok(g.xs[0])) out.push({ x: g.xs[0], y: pr.h / 2, i: 0 }); return out }
  if (d.type === 'long' || d.type === 'short') {
    const ySl = d.sl != null ? pr.y(d.sl) : null
    if (ok(g.xs[0]) && ok(g.ys[0])) out.push({ x: g.xs[0], y: g.ys[0], i: 0 })
    if (ok(g.xs[1]) && ok(g.ys[1])) out.push({ x: g.xs[1], y: g.ys[1], i: 1 })
    if (ok(g.xs[0]) && ok(ySl)) out.push({ x: g.xs[0], y: ySl, i: 2 })
    return out
  }
  d.points.forEach((_p, i) => { if (ok(g.xs[i]) && ok(g.ys[i])) out.push({ x: g.xs[i]!, y: g.ys[i]!, i }) })
  if (d.type === 'rect' && out.length === 2) {
    const [a, b] = out
    out.push({ x: a.x, y: b.y, i: 2 }, { x: b.x, y: a.y, i: 3 })
    // 四邊中點：4 左、5 右、6 上、7 下，可單獨拉動一個邊界
    const l = Math.min(a.x, b.x), r = Math.max(a.x, b.x), t = Math.min(a.y, b.y), bt = Math.max(a.y, b.y)
    if (r - l > 28) out.push({ x: (l + r) / 2, y: t, i: 6 }, { x: (l + r) / 2, y: bt, i: 7 })
    if (bt - t > 28) out.push({ x: l, y: (t + bt) / 2, i: 4 }, { x: r, y: (t + bt) / 2, i: 5 })
  }
  return out
}

export function hitTest(d: Drawing, pr: Proj, mx: number, my: number, selected: boolean): { part: 'body' | number } | null {
  if (d.hidden) return null
  if (selected && !d.locked) {
    for (const h of handles(d, pr)) if (dist(mx, my, h.x, h.y) <= 7) return { part: h.i }
  }
  const g = geo(d, pr)
  const [x0, x1] = g.xs, [y0, y1] = g.ys
  const tol = 5
  switch (d.type) {
    case 'trend': return x0 != null && x1 != null && y0 != null && y1 != null && segDist(mx, my, x0, y0, x1, y1) <= tol ? { part: 'body' } : null
    case 'ray': {
      if (x0 == null || x1 == null || y0 == null || y1 == null) return null
      const [ex, ey] = extendRay(x0, y0, x1, y1, pr.w, pr.h)
      return segDist(mx, my, x0, y0, ex, ey) <= tol ? { part: 'body' } : null
    }
    case 'hline': return y0 != null && Math.abs(my - y0) <= tol ? { part: 'body' } : null
    case 'hray': return y0 != null && x0 != null && Math.abs(my - y0) <= tol && mx >= x0 - tol ? { part: 'body' } : null
    case 'vline': return x0 != null && Math.abs(mx - x0) <= tol ? { part: 'body' } : null
    case 'text': {
      if (x0 == null || y0 == null) return null
      const wv = Math.max(20, (d.text || '').length * (d.fontSize || 13) * 0.62)
      return mx >= x0 - 4 && mx <= x0 + wv + 4 && my >= y0 - (d.fontSize || 13) - 4 && my <= y0 + 6 ? { part: 'body' } : null
    }
    case 'rect': case 'fib': {
      if (x0 == null || x1 == null || y0 == null || y1 == null) return null
      const l = Math.min(x0, x1), r = d.extend ? pr.w : Math.max(x0, x1)
      const t = Math.min(y0, y1), b = Math.max(y0, y1)
      return mx >= l - tol && mx <= r + tol && my >= t - tol && my <= b + tol ? { part: 'body' } : null
    }
    case 'long': case 'short': {
      const ySl = d.sl != null ? pr.y(d.sl) : null
      if (x0 == null || x1 == null || y0 == null || y1 == null || ySl == null) return null
      const t = Math.min(y1, ySl), b = Math.max(y1, ySl)
      return mx >= Math.min(x0, x1) && mx <= Math.max(x0, x1) && my >= t && my <= b ? { part: 'body' } : null
    }
  }
  return null
}

export function render(c: CanvasRenderingContext2D, d: Drawing, pr: Proj, selected: boolean): void {
  if (d.hidden) return
  const g = geo(d, pr)
  const [x0, x1] = g.xs, [y0, y1] = g.ys
  c.save()
  c.strokeStyle = d.color
  c.fillStyle = d.color
  c.lineWidth = d.width || 1
  c.setLineDash(d.dash ? [5, 4] : [])
  c.font = `${d.fontSize || 12}px -apple-system, "Segoe UI", "Microsoft JhengHei", sans-serif`
  const line = (ax: number, ay: number, bx: number, by: number) => { c.beginPath(); c.moveTo(ax, ay); c.lineTo(bx, by); c.stroke() }
  switch (d.type) {
    case 'trend': if (x0 != null && x1 != null && y0 != null && y1 != null) line(x0, y0, x1, y1); break
    case 'ray':
      if (x0 != null && x1 != null && y0 != null && y1 != null) { const [ex, ey] = extendRay(x0, y0, x1, y1, pr.w, pr.h); line(x0, y0, ex, ey) }
      break
    case 'hline':
      if (y0 != null) { line(0, y0, pr.w, y0); c.fillText((d.text ? d.text + ' ' : '') + fmtP(d.points[0].p), 6, y0 - 4) }
      break
    case 'hray':
      if (y0 != null && x0 != null) { line(x0, y0, pr.w, y0); c.fillText((d.text ? d.text + ' ' : '') + fmtP(d.points[0].p), Math.max(6, x0 + 4), y0 - 4) }
      break
    case 'vline': if (x0 != null) { line(x0, 0, x0, pr.h); if (d.text) c.fillText(d.text, x0 + 4, 14) } break
    case 'text': if (x0 != null && y0 != null) c.fillText(d.text || '文字', x0, y0); break
    case 'rect':
      if (x0 != null && x1 != null && y0 != null && y1 != null) {
        const l = Math.min(x0, x1), r = d.extend ? pr.w + 2 : Math.max(x0, x1)
        const t = Math.min(y0, y1), b = Math.max(y0, y1)
        c.fillStyle = d.fill || 'rgba(168,85,247,0.18)'
        c.fillRect(l, t, r - l, b - t)
        c.strokeRect(l, t, r - l, b - t)
        if (d.text) { c.fillStyle = d.color; c.fillText(d.text, l + 4, t + 14) }
        if (selected) {
          // 量測標籤：價差、百分比、根數（延伸時不計根數）
          const pa = d.points[0].p, pb = d.points[1].p
          const hi = Math.max(pa, pb), lo = Math.min(pa, pb)
          const bars = pr.ms ? Math.round(Math.abs(d.points[1].t - d.points[0].t) / pr.ms) : null
          const txt = `${fmtP(hi - lo)}（${lo > 0 ? ((hi / lo - 1) * 100).toFixed(2) : '0.00'}%）` + (d.extend ? ' · 向右延伸' : bars != null ? ` · ${bars} 根` : '')
          c.setLineDash([]); c.font = '11px -apple-system, "Segoe UI", "Microsoft JhengHei", sans-serif'
          const tw = c.measureText(txt).width + 12
          const lx = Math.max(4, Math.min(l, pr.w - tw - 4)), ly = Math.min(b + 6, pr.h - 22)
          c.fillStyle = '#2962ff'; c.beginPath(); c.roundRect(lx, ly, tw, 18, 3); c.fill()
          c.fillStyle = '#fff'; c.fillText(txt, lx + 6, ly + 13)
        }
      }
      break
    case 'fib':
      if (x0 != null && x1 != null && y0 != null && y1 != null) {
        const l = Math.min(x0, x1), r = d.extend ? pr.w : Math.max(x0, x1)
        const pa = d.points[0].p, pb = d.points[1].p
        c.globalAlpha = 0.9
        for (const lv of FIB) {
          const price = pb + (pa - pb) * lv
          const y = pr.y(price)
          if (y == null) continue
          line(l, y, r, y)
          c.fillText(`${lv} (${fmtP(price)})`, l + 4, y - 3)
        }
        c.setLineDash([3, 3]); c.globalAlpha = 0.5; line(x0, y0, x1, y1)
      }
      break
    case 'long': case 'short': {
      const ySl = d.sl != null ? pr.y(d.sl) : null
      if (x0 == null || x1 == null || y0 == null || y1 == null || ySl == null) break
      const l = Math.min(x0, x1), wv = Math.abs(x1 - x0)
      const entry = d.points[0].p, tp = d.points[1].p, sl = d.sl!
      c.fillStyle = 'rgba(8,153,129,0.22)'; c.fillRect(l, Math.min(y0, y1), wv, Math.abs(y1 - y0))
      c.fillStyle = 'rgba(242,54,69,0.22)'; c.fillRect(l, Math.min(y0, ySl), wv, Math.abs(ySl - y0))
      c.strokeStyle = '#9ca3af'; line(l, y0, l + wv, y0)
      const risk = Math.abs(entry - sl), rew = Math.abs(tp - entry)
      c.fillStyle = '#e5e7eb'
      c.fillText(`TP ${fmtP(tp)}（${(rew / entry * 100).toFixed(2)}%）`, l + 4, y1 + (y1 < y0 ? 14 : -5))
      c.fillText(`SL ${fmtP(sl)}（${(risk / entry * 100).toFixed(2)}%）`, l + 4, ySl + (ySl < y0 ? 14 : -5))
      c.fillText(`${d.type === 'long' ? 'Long' : 'Short'} ${fmtP(entry)}　RR ${risk > 0 ? (rew / risk).toFixed(2) : '—'}`, l + 4, y0 - 5)
      break
    }
  }
  if (selected) {
    c.setLineDash([])
    for (const h of handles(d, pr)) {
      c.beginPath()
      if (h.i >= 4) c.rect(h.x - 4, h.y - 4, 8, 8); else c.arc(h.x, h.y, 5, 0, Math.PI * 2)
      c.fillStyle = '#ffffff'; c.fill(); c.strokeStyle = d.locked ? '#6b7280' : '#2962ff'; c.lineWidth = 1.5; c.stroke()
    }
  }
  c.restore()
}

/** 拖曳：part 為 body 時整體平移（時間以原錨點差值計），否則移動單一控制點。 */
export function applyDrag(orig: Drawing, part: 'body' | number, from: Pt, to: Pt): Drawing {
  const dt = to.t - from.t, dp = to.p - from.p
  const d: Drawing = { ...orig, points: orig.points.map((p) => ({ ...p })) }
  if (part === 'body') {
    d.points = d.points.map((p) => ({ t: p.t + dt, p: p.p + dp }))
    if (d.sl != null) d.sl += dp
    return d
  }
  if (d.type === 'long' || d.type === 'short') {
    if (part === 0) { d.points[0] = { t: to.t, p: to.p } }
    else if (part === 1) d.points[1] = { t: to.t, p: to.p }
    else d.sl = to.p
    // 維持方向正確：long 的 TP 在上、SL 在下
    const e = d.points[0].p
    if (d.type === 'long') { d.points[1].p = Math.max(d.points[1].p, e); d.sl = Math.min(d.sl ?? e, e) }
    else { d.points[1].p = Math.min(d.points[1].p, e); d.sl = Math.max(d.sl ?? e, e) }
    return d
  }
  if (d.type === 'rect' && (part === 2 || part === 3)) {
    if (part === 2) { d.points[0].t = to.t; d.points[1].p = to.p } else { d.points[1].t = to.t; d.points[0].p = to.p }
    return d
  }
  if (d.type === 'rect' && typeof part === 'number' && part >= 4 && part <= 7) {
    const [a, b] = d.points
    if (part === 4) (a.t <= b.t ? a : b).t = to.t
    else if (part === 5) { (a.t <= b.t ? b : a).t = to.t; d.extend = false } // 拉右邊界即改為固定右緣
    else if (part === 6) (a.p >= b.p ? a : b).p = to.p
    else (a.p >= b.p ? b : a).p = to.p
    return d
  }
  if (typeof part === 'number' && d.points[part]) d.points[part] = { t: to.t, p: to.p }
  return d
}
