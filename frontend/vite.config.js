import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { defineConfig, loadEnv } from 'vite'
import { fileURLToPath } from 'node:url'

export default defineConfig(({ mode }) => {
  // Only this application's env files are loaded; only VITE_* reaches clients.
  const env = loadEnv(mode, fileURLToPath(new URL('.', import.meta.url)), '')
  return {
    plugins: [react(), tailwindcss()],
    build: {
      rolldownOptions: {
        output: {
          codeSplitting: {
            groups: [{ name: 'react-vendor', test: /[\\/]node_modules[\\/](?:react|react-dom|scheduler|react-router|react-router-dom)[\\/]/ }],
          },
        },
      },
    },
    server: {
      host: env.FRONTEND_HOST || '127.0.0.1',
      port: Number(env.FRONTEND_PORT || 5173),
      strictPort: true,
      proxy: {
        '/api': { target: env.FASTAPI_PROXY_TARGET || 'http://127.0.0.1:8000', changeOrigin: true },
        '/integrations': {
          target: env.NODE_PROXY_TARGET || 'http://127.0.0.1:3001',
          changeOrigin: true,
          rewrite: (path) => path.replace(/^\/integrations(?=\/|$)/, ''),
        },
      },
    },
    test: { environment: 'jsdom', setupFiles: './src/test/setup.js', clearMocks: true },
  }
})
