import { create } from 'zustand'
import { api, ApiErr, MIN, uid } from './api'
import type { AdvanceResult, Drawing, Ev, Snapshot } from './api'

export interface ChartCfg { tf: string }
export interface UiSettings {
  favorites: string[]
  layout: 1 | 2 | 4
  charts: ChartCfg[]
  rsi: { show: boolean; period: number; live: boolean }
  showVolume: boolean
  magnet: boolean
  styles: Record<string, Partial<Drawing>>
  rightOpen: boolean
  bottomOpen: boolean
  bottomH: number
  /** 設定版本：用於一次性遷移舊預設值 */
  v: number
  texts: string[]
}
export const DEFAULT_UI: UiSettings = {
  favorites: ['1m', '3m', '5m', '15m', '30m', '1H', '4H', '1D', '1W'],
  layout: 1,
  charts: [{ tf: '15m' }, { tf: '1m' }, { tf: '4H' }, { tf: '1H' }],
  rsi: { show: true, period: 14, live: true },
  showVolume: true,
  magnet: false,
  styles: {},
  rightOpen: true,
  bottomOpen: true,
  bottomH: 200,
  v: 2,
  texts: ['BOS', 'CHoCH', 'Swing High', 'Swing Low', 'OB', 'FVG', 'Liquidity Sweep', 'EQH', 'EQL'],
}
export const SPEEDS: { label: string; n: number; delay: number }[] = [
  { label: '1 分/秒', n: 1, delay: 1000 }, { label: '2 分/秒', n: 1, delay: 500 }, { label: '5 分/秒', n: 1, delay: 200 },
  { label: '10 分/秒', n: 1, delay: 100 }, { label: '30 分/秒', n: 3, delay: 100 }, { label: '60 分/秒', n: 6, delay: 100 },
  { label: '240 分/秒', n: 24, delay: 100 },
]

export interface Toast { id: number; kind: 'info' | 'ok' | 'warn' | 'err'; text: string; href?: string }
type UndoItem = { before: Drawing | null; after: Drawing | null }

interface AppState {
  ready: boolean
  bt: Snapshot | null
  settings: any // 後端設定（sessions、levels…）
  ui: UiSettings
  activeChart: number
  tool: string
  selected: string | null
  playing: boolean
  busy: boolean
  speed: number
  dialog: string | null
  toasts: Toast[]
  lastStop: AdvanceResult['stop'] | null
  undo: UndoItem[]
  redo: UndoItem[]
  clipboard: Drawing | null
  orderPrefill: { limit?: string; sl?: string; tp?: string; side?: 'long' | 'short'; n: number } | null
  init(): Promise<void>
  toast(kind: Toast['kind'], text: string, href?: string): void
  dropToast(id: number): void
  setUi(patch: Partial<UiSettings>): void
  setChartTf(i: number, tf: string): void
  saveSetting(k: string, v: any): Promise<void>
  openBacktest(id: string | null): Promise<void>
  setBt(bt: Snapshot): void
  advance(body: { minutes?: number; next_bar_tf?: string }): Promise<AdvanceResult | null>
  jump(minutes: number): Promise<void>
  play(): void
  pause(): void
  op(type: string, payload: any, quiet?: boolean): Promise<boolean>
  putDrawing(d: Drawing, record?: boolean): Promise<void>
  deleteDrawing(id: string, record?: boolean): Promise<void>
  undoDraw(): Promise<void>
  redoDraw(): Promise<void>
  rewind(to: number): Promise<void>
}

let queue: Promise<any> = Promise.resolve()
function serial<T>(fn: () => Promise<T>): Promise<T> {
  const p = queue.then(fn, fn)
  queue = p.catch(() => undefined)
  return p
}
let toastId = 1
let playToken = 0
let uiTimer: any = null

const EVENT_TEXT: Record<string, string> = {
  limit_fill: '限價成交', market_fill: '市價成交', sl: 'SL 觸發', tp: 'TP 成交', liquidation: '⚠ 強制平倉（餘額歸零）', partial_close: '手動減倉成交',
  alert: '價格提醒', stop_price: '到達指定價格', session: '時段', order_rejected: '委託被拒', uncertain: '成交先後不明',
}
export function describeEvent(e: Ev): string {
  const base = EVENT_TEXT[e.type] || e.type
  if (e.type === 'order_rejected') return `${base}：${e.reason}`
  if (e.type === 'session') return `${base}：${e.name}`
  if (e.type === 'alert' || e.type === 'stop_price') return `${base} ${e.price}${e.note ? `（${e.note}）` : ''}`
  if (e.price) return `${base} @ ${e.price} × ${e.qty ?? ''}${e.pnl ? `，損益 ${Number(e.pnl).toFixed(2)}` : ''}`
  if (e.reason) return `${base}：${e.reason}`
  return base
}

export const useApp = create<AppState>((set, get) => ({
  ready: false, bt: null, settings: {}, ui: DEFAULT_UI, activeChart: 0, tool: 'cursor', selected: null,
  playing: false, busy: false, speed: 0, dialog: null, toasts: [], lastStop: null, undo: [], redo: [],
  clipboard: null, orderPrefill: null,

  async init() {
    const settings = await api.settings()
    const ui: UiSettings = { ...DEFAULT_UI, ...(settings.ui || {}) }
    ui.charts = [0, 1, 2, 3].map((i) => ui.charts?.[i] || DEFAULT_UI.charts[i])
    if ((settings.ui?.v ?? 1) < 2) {
      // v2：矩形預設不再向右延伸。舊版「存為預設樣式」會連同延伸一起記住，這裡只清掉該欄位。
      const rect = { ...(ui.styles?.rect || {}) }
      delete rect.extend
      ui.styles = { ...ui.styles, rect }
      ui.v = 2
    }
    set({ settings, ui, ready: true })
    const last = settings.last_backtest
    if (last) {
      try { await get().openBacktest(last) } catch { /* 可能已刪除 */ }
    }
    if (!get().bt) {
      const ds = await api.dataStatus()
      set({ dialog: ds.coverage.first == null ? 'data' : 'new' })
    }
  },
  toast(kind, text, href) {
    const id = toastId++
    set((s) => ({ toasts: [...s.toasts.slice(-4), { id, kind, text, href }] }))
    setTimeout(() => get().dropToast(id), kind === 'err' || kind === 'warn' ? 9000 : 4500)
  },
  dropToast(id) { set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })) },
  setUi(patch) {
    const ui = { ...get().ui, ...patch }
    set({ ui })
    clearTimeout(uiTimer)
    uiTimer = setTimeout(() => api.putSetting('ui', get().ui).catch(() => undefined), 400)
  },
  setChartTf(i, tf) {
    const charts = get().ui.charts.map((c, j) => (j === i ? { ...c, tf } : c))
    get().setUi({ charts })
  },
  async saveSetting(k, v) {
    await api.putSetting(k, v)
    set((s) => ({ settings: { ...s.settings, [k]: v } }))
  },
  async openBacktest(id) {
    get().pause()
    if (!id) { set({ bt: null }); return }
    const bt = await serial(() => api.backtest(id))
    set({ bt, selected: null, undo: [], redo: [], lastStop: null })
    api.putSetting('last_backtest', id).catch(() => undefined)
    if (bt.data_issues?.length) get().toast('warn', '此回測使用過的行情與目前資料不符或缺失：僅可檢視，無法續播。')
  },
  setBt(bt) {
    const cur = get().bt
    // 丟棄舊回應：不同回測、或版本較舊者不得帶回狀態
    if (cur && (cur.id !== bt.id || bt.state_version < cur.state_version)) return
    set({ bt })
  },
  async advance(body) {
    const bt0 = get().bt
    if (!bt0) return null
    return serial(async () => {
      const bt = get().bt
      if (!bt || bt.id !== bt0.id) return null
      set({ busy: true })
      try {
        const r = await api.advance(bt.id, { ...body, state_version: bt.state_version })
        if (get().bt?.id !== r.id) return null
        get().setBt(r)
        set({ lastStop: r.stop })
        const st = r.stop
        if (st.reason === 'event') get().toast('info', '已暫停：' + (st.events as Ev[]).map(describeEvent).join('；'))
        else if (st.reason === 'gap') { get().pause(); get().toast('err', '遇到行情缺漏，已停在缺口前。請至「資料」修復後續播。') }
        else if (st.reason === 'end') get().toast('info', '已到回測區間終點，保留持倉與委託。可延長終點後續播。')
        else if (st.reason === 'seen') set({ dialog: 'seen' })
        for (const e of r.new_events) {
          if (e.type === 'order_rejected') get().toast('warn', describeEvent(e))
          else if (st.reason !== 'event' && ['limit_fill', 'market_fill', 'sl', 'tp', 'liquidation', 'partial_close', 'alert', 'stop_price'].includes(e.type)) get().toast('info', describeEvent(e))
        }
        return r
      } catch (e) {
        get().pause()
        if (e instanceof ApiErr && e.status === 409 && e.data?.current) get().setBt({ ...get().bt!, ...e.data.current })
        else get().toast('err', (e as Error).message)
        return null
      } finally { set({ busy: false }) }
    })
  },
  async jump(minutes) {
    // 長距離跳播分段送出（每段最多一天），逐分鐘撮合仍在後端進行；可隨時中止
    const token = ++playToken
    set({ playing: true })
    let left = minutes
    while (left > 0 && token === playToken) {
      const n = Math.min(left, 1440)
      const r = await get().advance({ minutes: n })
      if (!r || r.stop.reason !== 'target') break
      left -= n
    }
    if (token === playToken) set({ playing: false })
  },
  play() {
    if (get().playing || !get().bt) return
    const token = ++playToken
    set({ playing: true })
    const loop = async () => {
      while (token === playToken) {
        const sp = SPEEDS[get().speed]
        const t0 = performance.now()
        const r = await get().advance({ minutes: sp.n })
        if (token !== playToken) return
        if (!r || r.stop.reason !== 'target') { set({ playing: false }); return }
        const wait = sp.delay - (performance.now() - t0)
        if (wait > 0) await new Promise((res) => setTimeout(res, wait))
      }
    }
    void loop()
  },
  pause() { playToken++; if (get().playing) set({ playing: false }) },
  async op(type, payload, quiet) {
    const bt0 = get().bt
    if (!bt0) return false
    if (!type.startsWith('draw_') && type !== 'set_note') get().pause() // 播放中下單或改單先停在已提交的 T
    const op_id = uid()
    return serial(async () => {
      const bt = get().bt
      if (!bt || bt.id !== bt0.id) return false
      try {
        const r = await api.op(bt.id, { type, payload, op_id, state_version: bt.state_version })
        get().setBt(r)
        if (['place_order', 'modify_order', 'close_position', 'set_protection'].includes(type) && r.effective_from != null) {
          const d = new Date(r.effective_from + 8 * 3600_000)
          get().toast('ok', `已受理，實際生效界線 ${String(d.getUTCHours()).padStart(2, '0')}:${String(d.getUTCMinutes()).padStart(2, '0')}（下一根 1m 起）`)
        }
        return true
      } catch (e) {
        if (e instanceof ApiErr && e.status === 409 && e.data?.current) get().setBt({ ...get().bt!, ...e.data.current })
        if (!quiet || !(e instanceof ApiErr)) get().toast('err', (e as Error).message)
        return false
      }
    })
  },
  async putDrawing(d, record = true) {
    const before = get().bt?.drawings[d.id] || null
    // 先本地套用，畫面即時；後端確認後以伺服器狀態為準
    const bt = get().bt
    if (bt) set({ bt: { ...bt, drawings: { ...bt.drawings, [d.id]: d } } })
    const ok = await get().op('draw_put', { drawing: d })
    if (ok && record) set((s) => ({ undo: [...s.undo.slice(-99), { before, after: d }], redo: [] }))
  },
  async deleteDrawing(id, record = true) {
    const before = get().bt?.drawings[id] || null
    if (!before) return
    const ok = await get().op('draw_delete', { id })
    if (ok && record) set((s) => ({ undo: [...s.undo.slice(-99), { before, after: null }], redo: [], selected: s.selected === id ? null : s.selected }))
  },
  // 繪圖復原 / 重做：只影響繪圖物件，不可撤銷成交
  async undoDraw() {
    const it = get().undo[get().undo.length - 1]
    if (!it) return
    set((s) => ({ undo: s.undo.slice(0, -1) }))
    if (it.before) await get().putDrawing(it.before, false)
    else if (it.after) await get().deleteDrawing(it.after.id, false)
    set((s) => ({ redo: [...s.redo, it] }))
  },
  async redoDraw() {
    const it = get().redo[get().redo.length - 1]
    if (!it) return
    set((s) => ({ redo: s.redo.slice(0, -1) }))
    if (it.after) await get().putDrawing(it.after, false)
    else if (it.before) await get().deleteDrawing(it.before.id, false)
    set((s) => ({ undo: [...s.undo, it] }))
  },
  async rewind(to) {
    const bt = get().bt
    if (!bt) return
    get().pause()
    await serial(async () => {
      try {
        const cur = get().bt!
        const pv = await api.rewind(cur.id, { state_version: cur.state_version, to })
        const msg = `回退到 ${new Date(to + 8 * 3600_000).toISOString().slice(0, 16).replace('T', ' ')}（台北）？\n` +
          `將捨棄此時點之後的 ${pv.discard_ops} 筆操作（下單、繪圖等），且無法復原。`
        if (!window.confirm(msg)) return
        const r = await api.rewind(cur.id, { state_version: cur.state_version, to, confirm: true })
        set({ bt: r, undo: [], redo: [], selected: null, lastStop: null }) // 清空失效的繪圖重做紀錄
        get().toast('ok', `已回退，捨棄 ${r.discarded_ops} 筆操作`)
      } catch (e) { get().toast('err', (e as Error).message) }
    })
  },
}))

export const nextBarMinutes = (T: number, ms: number) => Math.round((ms - (T % ms)) / MIN)
