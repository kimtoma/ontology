import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

import { DEV_PORT, rewriteDevOrigin, SERVICE } from './dev-proxy.ts'

const configure = (proxy: Parameters<typeof rewriteDevOrigin>[0]) => rewriteDevOrigin(proxy, DEV_PORT)

// Built into ontology/web/static/dist/ (committed) and served by FastAPI at /ui/.
export default defineConfig({
  base: '/ui/',
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: [
      { find: '@', replacement: path.resolve(import.meta.dirname, './src') },
    ],
  },
  build: {
    outDir: path.resolve(import.meta.dirname, '../ontology/web/static/dist'),
    emptyOutDir: true,
    chunkSizeWarningLimit: 1000,
  },
  server: {
    port: DEV_PORT,
    strictPort: true, // the Origin rewrite in dev-proxy.ts is tied to this port
    proxy: {
      '/api': { target: SERVICE, changeOrigin: true, configure },
      '/v1': { target: SERVICE, changeOrigin: true, configure },
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test/setup.ts'],
  },
})
