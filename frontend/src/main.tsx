import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import { probes } from './chart/bus'
import { useApp } from './store'

;(window as any).__brl = { store: useApp, probes }

createRoot(document.getElementById('root')!).render(<App />)
