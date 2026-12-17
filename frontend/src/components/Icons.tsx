// 內建線條圖示（自繪 SVG，無外部相依）。24×24 視框，筆畫跟隨文字顏色。
import type { ReactNode } from 'react'

const dot = (x: number, y: number, r = 1.9) => <circle cx={x} cy={y} r={r} fill="var(--icon-fill, #1e222d)" />

const P: Record<string, ReactNode> = {
  // ---- 繪圖工具
  cursor: <><path d="M12 3v6M12 15v6M3 12h6M15 12h6" /><circle cx="12" cy="12" r="1" fill="currentColor" stroke="none" /></>,
  trend: <><path d="M5.5 18.5 18.5 5.5" />{dot(5, 19)}{dot(19, 5)}</>,
  ray: <><path d="M5.5 18.5 21 3" />{dot(5, 19)}{dot(13, 11)}</>,
  hline: <><path d="M2 12h20" />{dot(12, 12)}</>,
  hray: <><path d="M6 12h16" />{dot(5, 12)}</>,
  vline: <><path d="M12 2v20" />{dot(12, 12)}</>,
  rect: <><rect x="4.5" y="6.5" width="15" height="11" rx=".5" />{dot(4.5, 6.5)}{dot(19.5, 17.5)}</>,
  text: <path d="M6 6h12M12 6v13M9.5 19h5" />,
  fib: <><path d="M3 5h18M3 10h18M3 14.5h18M3 19h18" />{dot(6, 5)}{dot(18, 19)}</>,
  long: <><path d="M4 19h16M4 12h16" strokeDasharray="2 2" /><path d="M12 16V5M8 9l4-4 4 4" /></>,
  short: <><path d="M4 5h16M4 12h16" strokeDasharray="2 2" /><path d="M12 8v11M8 15l4 4 4-4" /></>,
  magnet: <path d="M5 4h4v8a3 3 0 0 0 6 0V4h4v8a7 7 0 0 1-14 0V4ZM5 8h4M15 8h4" />,
  undo: <path d="M8 5 4 9l4 4M4 9h10a5 5 0 0 1 0 10h-3" />,
  redo: <path d="m16 5 4 4-4 4M20 9H10a5 5 0 0 0 0 10h3" />,
  list: <path d="M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01" />,
  // ---- 回放
  play: <path d="M8 5.5v13l10.5-6.5L8 5.5Z" fill="currentColor" />,
  pause: <path d="M8 5v14M16 5v14" strokeWidth="2.6" />,
  rewind: <path d="M11 6 4 12l7 6V6ZM20 6l-7 6 7 6V6Z" />,
  next: <path d="M6 5.5v13l9-6.5-9-6.5ZM18.5 5v14" />,
  toEnd: <path d="m5 6 7 6-7 6M13 6l7 6-7 6" />,
  clock: <><circle cx="12" cy="12" r="8.5" /><path d="M12 7v5l3.5 2" /></>,
  // ---- 版面
  layout1: <rect x="4" y="5" width="16" height="14" rx="1.5" />,
  layout2: <><rect x="4" y="5" width="16" height="14" rx="1.5" /><path d="M12 5v14" /></>,
  layout4: <><rect x="4" y="5" width="16" height="14" rx="1.5" /><path d="M12 5v14M4 12h16" /></>,
  // ---- 功能
  database: <><ellipse cx="12" cy="6" rx="7" ry="2.8" /><path d="M5 6v6c0 1.5 3.1 2.8 7 2.8s7-1.3 7-2.8V6M5 12v6c0 1.5 3.1 2.8 7 2.8s7-1.3 7-2.8v-6" /></>,
  plus: <path d="M12 5v14M5 12h14" />,
  folder: <path d="M3.5 7.5a2 2 0 0 1 2-2h4l2 2.5h7a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2V7.5Z" />,
  strategy: <><rect x="5" y="4.5" width="14" height="16" rx="1.5" /><path d="M9 3.5h6v3H9zM8.5 11l1.5 1.5 2.5-3M8.5 16h7M14 11.5h1.5" /></>,
  report: <path d="M4 20h16M7 17v-5M12 17V6M17 17v-8" />,
  backup: <path d="M12 4v10M8 10l4 4 4-4M5 16v2a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-2" />,
  settings: <><circle cx="12" cy="12" r="2.8" /><path d="M12 3.5v2.2M12 18.3v2.2M3.5 12h2.2M18.3 12h2.2M6 6l1.6 1.6M16.4 16.4 18 18M18 6l-1.6 1.6M7.6 16.4 6 18" /></>,
  camera: <><path d="M4 8.5a1.5 1.5 0 0 1 1.5-1.5H8l1.3-2h5.4L16 7h2.5A1.5 1.5 0 0 1 20 8.5v9a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 17.5v-9Z" /><circle cx="12" cy="13" r="3.2" /></>,
  help: <><circle cx="12" cy="12" r="8.5" /><path d="M9.6 9.5a2.5 2.5 0 1 1 3.6 2.3c-.8.4-1.2 1-1.2 1.9M12 16.8h.01" /></>,
  indicators: <path d="M4 18c3 0 3-10 6-10s2.5 6 5 6 2.5-8 5-8M4 21h16" />,
  // ---- 物件操作
  lock: <><rect x="5.5" y="10.5" width="13" height="9" rx="1.5" /><path d="M8.5 10.5V8a3.5 3.5 0 0 1 7 0v2.5" /></>,
  unlock: <><rect x="5.5" y="10.5" width="13" height="9" rx="1.5" /><path d="M8.5 10.5V8a3.5 3.5 0 0 1 6.6-1.6" /></>,
  eye: <><path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12Z" /><circle cx="12" cy="12" r="2.8" /></>,
  eyeOff: <path d="M4 4l16 16M9.9 5.8A9 9 0 0 1 12 5.5c6 0 9.5 6.5 9.5 6.5a16 16 0 0 1-3 3.8M14.5 14.6A3 3 0 0 1 9.4 9.5M6.3 7.3A16 16 0 0 0 2.5 12S6 18.5 12 18.5c1.3 0 2.5-.3 3.6-.8" />,
  copy: <><rect x="8.5" y="8.5" width="11" height="11" rx="1.5" /><path d="M15.5 5.5v-.5a1.5 1.5 0 0 0-1.5-1.5H5A1.5 1.5 0 0 0 3.5 5v9A1.5 1.5 0 0 0 5 15.5h.5" /></>,
  trash: <path d="M4.5 7h15M9.5 7V4.5h5V7M6.5 7l.8 12a1.5 1.5 0 0 0 1.5 1.4h6.4a1.5 1.5 0 0 0 1.5-1.4l.8-12M10 11v5.5M14 11v5.5" />,
  star: <path d="m12 4 2.4 5 5.5.7-4 3.8 1 5.5-4.9-2.7L7.1 19l1-5.5-4-3.8L9.6 9 12 4Z" />,
  dash: <path d="M3 12h4M10 12h4M17 12h4" />,
  extend: <path d="M3 12h15M14 7.5l4.5 4.5-4.5 4.5M21 5v14" />,
  bell: <path d="M6 16.5V11a6 6 0 0 1 12 0v5.5l1.5 1.5h-15L6 16.5ZM10 20.5a2.2 2.2 0 0 0 4 0" />,
  pauseAt: <><circle cx="12" cy="12" r="8.5" /><path d="M10 9v6M14 9v6" /></>,
  pencil: <path d="M4 20l1-4L16.5 4.5l3 3L8 19l-4 1ZM14 7l3 3" />,
  reset: <path d="M4.5 12a7.5 7.5 0 1 0 2.3-5.4M4 4.5v4h4" />,
  close: <path d="M6 6l12 12M18 6 6 18" />,
  chevDown: <path d="m6 9.5 6 6 6-6" />,
  chevUp: <path d="m6 14.5 6-6 6 6" />,
  chevLeft: <path d="m14.5 6-6 6 6 6" />,
  chevRight: <path d="m9.5 6 6 6-6 6" />,
  wallet: <><rect x="3.5" y="6" width="17" height="13" rx="2" /><path d="M3.5 10h17M16 14.5h1.5" /></>,
}

export function Icon({ name, size = 18, className }: { name: string; size?: number; className?: string }) {
  return (
    <svg className={`ic ${className || ''}`} width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {P[name] || null}
    </svg>
  )
}
