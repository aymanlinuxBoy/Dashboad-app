import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// In development, /api goes to the FastAPI backend (python3 -m api, default port 8088).
// In the container, the built files are served by the backend itself, so the proxy is unused there.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      // changeOrigin sends the backend's own Host header, so its Host check accepts the request.
      '/api': { target: 'http://127.0.0.1:8088', changeOrigin: true },
    },
  },
})
