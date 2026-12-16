// 後端 API 封裝。所有行情都由後端依 T 截斷後才送到前端。
export type Bar = [t: number, o: number, h: number, l: number, c: number, v: number, rsi: number | null, gap: number];

export interface Position { trade_id: number; side: 'long' | 'short'; qty: string; entry_price: string; entry_T: number; sl: string | null; tp: string | null }
export interface EntryOrder { id: number; side: 'long' | 'short'; type: 'market' | 'limit'; qty: string; limit: string | null; sl: string | null; tp: string | null; placed_T: number }
export interface Exit { minute: number; at_open: boolean; price: string; qty: string; reason: string; fee: string; pnl: string }
export interface Trade {
  id: number; side: 'long' | 'short'; order_type: string; entry_T: number; entry_price: string; qty: string;
  initial_sl: string | null; initial_tp: string | null; risk: string | null; entry_fee: string; exits: Exit[];
  closed_T: number | null; net: string | null; r: string | null; uncertain: boolean; uncertain_reason: string | null;
  alt_net: string | null; unestimated: boolean; notes: string; exit_reason?: string;
  backtest_name?: string; strategy_label?: string; account_name?: string;
}
export interface Alert { id: number; price: string; dir: 'up' | 'down'; created_T: number; kind: 'alert' | 'stop_price'; note: string; triggered_T: number | null }
export interface Ev { T: number; type: string; [k: string]: any }
export interface Pt { t: number; p: number }
export interface Drawing {
  id: string; type: string; points: Pt[]; color: string; width: number; dash?: boolean; fill?: string;
  text?: string; fontSize?: number; locked?: boolean; hidden?: boolean; extend?: boolean; sl?: number; name?: string;
}
export interface Snapshot {
  id: string; name: string; mode: 'practice' | 'formal'; account_id: string; strategy: any;
  T: number; start_T: number; end_T: number | null; max_T: number; state_version: number;
  config: { pause: Record<string, boolean> }; initial: string; balance: string; fee_bps: string; slip_bps: string; leverage: number; liquidation?: boolean; liq_price?: string | null;
  last_close: string | null; unrealized: string; equity: string; position: Position | null;
  entry_order: EntryOrder | null; reduce_orders: { id: number; qty: string; placed_T: number }[];
  alerts: Alert[]; trades: Trade[]; events: Ev[]; drawings: Record<string, Drawing>;
  seen_ack: boolean; at_end: boolean; data_issues?: { day: number; problem: string }[];
  seen_overlaps?: { id: string; name: string; mode: string; from: number; to: number }[];
  validation?: any; select_info?: any;
}
export interface AdvanceResult extends Snapshot { stop: { reason: string; [k: string]: any }; advanced: number; new_events: Ev[] }

export class ApiErr extends Error {
  status: number; data: any
  constructor(status: number, data: any) { super(data?.error || `HTTP ${status}`); this.status = status; this.data = data }
}

async function req<T>(method: string, url: string, body?: any, raw?: BodyInit): Promise<T> {
  const r = await fetch(url, {
    method,
    headers: raw ? { 'Content-Type': 'application/octet-stream' } : body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
    body: raw ?? (body !== undefined ? JSON.stringify(body) : undefined),
  })
  let data: any = null
  try { data = await r.json() } catch { /* 非 JSON */ }
  if (!r.ok) throw new ApiErr(r.status, data)
  return data as T
}

export const uid = () => (crypto.randomUUID ? crypto.randomUUID() : String(Math.random()).slice(2) + Date.now()).replace(/-/g, '')

export const api = {
  status: () => req<any>('GET', '/api/status'),
  settings: () => req<any>('GET', '/api/settings'),
  putSetting: (k: string, value: any) => req<any>('PUT', `/api/settings/${k}`, { value }),
  dataStatus: () => req<any>('GET', '/api/data/status'),
  download: (b: any) => req<any>('POST', '/api/data/download', b),
  cancelDownload: () => req<any>('POST', '/api/data/cancel', {}),
  verifyTf: (month: string) => req<any>('POST', '/api/data/verify_tf', { month }),
  cleanup: () => req<any>('POST', '/api/data/cleanup', {}),
  accounts: () => req<any[]>('GET', '/api/accounts'),
  createAccount: (name: string) => req<any>('POST', '/api/accounts', { name }),
  strategies: () => req<any[]>('GET', '/api/strategies'),
  saveStrategy: (b: any) => req<any>('POST', '/api/strategies', b),
  backtests: () => req<any[]>('GET', '/api/backtests'),
  createBacktest: (b: any) => req<Snapshot>('POST', '/api/backtests', b),
  backtest: (id: string) => req<Snapshot>('GET', `/api/backtests/${id}`),
  deleteBacktest: (id: string) => req<any>('DELETE', `/api/backtests/${id}`),
  advance: (id: string, b: any) => req<AdvanceResult>('POST', `/api/backtests/${id}/advance`, b),
  op: (id: string, b: any) => req<Snapshot & { duplicate?: boolean; effective_from?: number }>('POST', `/api/backtests/${id}/op`, b),
  rewind: (id: string, b: any) => req<any>('POST', `/api/backtests/${id}/rewind`, b),
  setConfig: (id: string, b: any) => req<any>('PUT', `/api/backtests/${id}/config`, b),
  setEnd: (id: string, end_T: number | null) => req<Snapshot>('PUT', `/api/backtests/${id}/end`, { end_T }),
  klines: (id: string, tf: string, opts: { before?: number; limit?: number; rsi?: number | null; rsiLive?: boolean }) => {
    const q = new URLSearchParams({ tf, limit: String(opts.limit ?? 300) })
    if (opts.before != null) q.set('before', String(opts.before))
    if (opts.rsi) { q.set('rsi', String(opts.rsi)); q.set('rsi_live', opts.rsiLive === false ? '0' : '1') }
    return req<{ T: number; state_version: number; tf: string; bars: Bar[]; has_more: boolean; forming: boolean }>('GET', `/api/backtests/${id}/klines?${q}`)
  },
  sessions: (id: string, start: number, end: number) => req<any>('GET', `/api/backtests/${id}/sessions?start=${start}&end=${end}`),
  report: (p: Record<string, string | number | null | undefined>) => {
    const q = new URLSearchParams()
    for (const [k, v] of Object.entries(p)) if (v !== null && v !== undefined && v !== '') q.set(k, String(v))
    return req<any>('GET', `/api/reports?${q}`)
  },
  backups: () => req<any[]>('GET', '/api/backups'),
  exportData: () => req<{ name: string; url: string }>('POST', '/api/export', {}),
  importInspect: (file: Blob) => req<any>('POST', '/api/import/inspect', undefined, file),
  importApply: (token: string) => req<any>('POST', '/api/import/apply', { token }),
  screenshot: (png: Blob) => req<{ name: string; url: string }>('POST', '/api/screenshots', undefined, png),
}

// ---- 時間顯示：一律 Asia/Taipei（UTC+8，無日光節約）----
export const TPE = 8 * 3600_000
const p2 = (n: number) => String(n).padStart(2, '0')
export function fmtT(ms: number | null | undefined, withDate = true): string {
  if (ms == null) return '—'
  const d = new Date(ms + TPE)
  const hm = `${p2(d.getUTCHours())}:${p2(d.getUTCMinutes())}`
  return withDate ? `${d.getUTCFullYear()}-${p2(d.getUTCMonth() + 1)}-${p2(d.getUTCDate())} ${hm}` : hm
}
export const WD = ['日', '一', '二', '三', '四', '五', '六']
export const fmtWd = (ms: number) => WD[new Date(ms + TPE).getUTCDay()]
export function fmtN(x: string | number | null | undefined, dp = 2): string {
  if (x == null || x === '') return '—'
  const n = Number(x)
  if (!isFinite(n)) return '—'
  return n.toLocaleString('en-US', { minimumFractionDigits: dp, maximumFractionDigits: dp })
}
export const MIN = 60_000

export function tfMs(tf: string): number {
  const m = /^(\d+)([mHhDdWwM])$/.exec(tf)
  if (!m) return MIN
  const n = Number(m[1])
  switch (m[2]) {
    case 'm': return n * MIN
    case 'H': case 'h': return n * 3600_000
    case 'D': case 'd': return n * 86400_000
    case 'W': case 'w': return 7 * 86400_000
    default: return 30 * 86400_000
  }
}
export function validTf(tf: string): string | null {
  const m = /^(\d{1,5})([mHhDdWwM])$/.exec(tf.trim())
  if (!m || Number(m[1]) <= 0) return null
  const n = Number(m[1]), u = m[2]
  if (u === 'M') return n === 1 ? '1M' : null
  if (u === 'W' || u === 'w') return n === 1 ? '1W' : null
  if (u === 'm') return `${n}m`
  if (u === 'H' || u === 'h') return `${n}H`
  return `${n}D`
}
