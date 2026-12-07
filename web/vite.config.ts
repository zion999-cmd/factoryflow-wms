import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

// The web product is served as static assets by FastAPI (or a reverse proxy). During
// development Vite proxies /v1 to the running API so cookies/CSRF behave like production.
export default defineConfig({
  plugins: [react()],
  // The product is mounted under /app by FastAPI, so assets and routes share that prefix.
  base: '/app/',
  build: { outDir: 'dist', sourcemap: false },
  server: {
    port: 5173,
    proxy: {
      '/v1': { target: process.env.FFWMS_API ?? 'http://127.0.0.1:8000', changeOrigin: false },
      '/health': { target: process.env.FFWMS_API ?? 'http://127.0.0.1:8000', changeOrigin: false },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/testing/setup.ts'],
    globals: true,
    include: ['src/**/*.test.ts', 'src/**/*.test.tsx'],
  },
});
