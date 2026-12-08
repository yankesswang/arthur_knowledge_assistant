import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// /__ai-news/api → horizon api_server.py（預設 :1700）
// 從其他裝置用區網 IP 開時，前端會走這個同源代理，不用另外開 :1700。
const HORIZON = process.env.HORIZON_API_ORIGIN || 'http://127.0.0.1:1700'
const proxy = {
  '/__ai-news': { target: HORIZON, changeOrigin: true, rewrite: (p: string) => p.replace(/^\/__ai-news/, '') },
}

export default defineConfig({
  plugins: [react()],
  server: { port: 1710, host: true, proxy },
  preview: { port: 1710, host: true, proxy },
})
