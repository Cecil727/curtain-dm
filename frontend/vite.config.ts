import path from 'node:path'

import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      '@': path.resolve(import.meta.dirname, './src'),
    },
  },
  server: {
    // 开发期前端只连本地后端：/api 全部代理到 FastAPI sidecar
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8756',
        changeOrigin: false,
      },
    },
  },
})
