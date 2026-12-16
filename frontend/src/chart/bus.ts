// 跨圖同步：十字游標按「時間」定位，不共用陣列索引。
type Cross = { from: number; t: number | null; price: number | null }
const subs = new Set<(c: Cross) => void>()
export const crossBus = {
  emit(c: Cross) { subs.forEach((f) => f(c)) },
  on(f: (c: Cross) => void) { subs.add(f); return () => { subs.delete(f) } },
}
export const shooters = new Map<number, () => HTMLCanvasElement | null>()
export const resetters = new Map<number, () => void>()
// 供自動化瀏覽器測試讀取圖表投影與已載入的 K（唯讀，不影響功能）
export const probes = new Map<number, { project: (t: number, p: number) => { x: number | null; y: number | null }; bars: () => unknown[] }>()
