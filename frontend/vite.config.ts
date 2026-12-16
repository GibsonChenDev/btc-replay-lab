import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// 所有資源本機打包，不使用 CDN；開發時把 /api 轉給本機後端。
export default defineConfig({
  plugins: [react()],
  build: { chunkSizeWarningLimit: 1200 },
  server: { host: '127.0.0.1', proxy: { '/api': 'http://127.0.0.1:8765', '/files': 'http://127.0.0.1:8765' } },
})
