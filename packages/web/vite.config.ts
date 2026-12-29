import { fileURLToPath } from 'node:url'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// In production, Nginx serves the app and the API from one address. The session
// cookie depends on it, so the dev server passes API calls on in the same way.
const api = { target: 'http://localhost:8000', xfwd: true }

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  // Never put a small font or picture into the CSS itself: nginx.conf only allows
  // files from our own address.
  build: { assetsInlineLimit: 0 },
  server: { port: 5174, strictPort: true, proxy: { '/v1': api, '/v2': api } },
  test: { environment: 'jsdom', setupFiles: './src/test/setup.ts', testTimeout: 20_000 },
})
