import assert from 'node:assert'
import { spawn } from 'node:child_process'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { parseEnv } from 'node:util'

import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, type ResolvedConfig } from 'vite'

import { validateEnvConfigBackend } from './env.ts'

const __dirname = import.meta.dirname
const envConfigBackend = {
  ...parseEnv(readFileSync(path.join(__dirname, '../.env'), 'utf8')),
  APP_ENV: process.env.APP_ENV,
}
assert(validateEnvConfigBackend(envConfigBackend))

// https://vite.dev/config/
export default defineConfig({
  plugins: [tailwindcss(), react({ compiler: { reportDiagnostics: true } }), compressHTML()],
  server: {
    // 5173 is commonly used by other local apps; portal owns 5175.
    port: 5175,
    strictPort: true,
    proxy: {
      // Forward portal /api/* calls to the Flask API during local development
      '/api': {
        // Flask binds 127.0.0.1 only; `localhost` can resolve to ::1 and ECONNREFUSED.
        target: 'http://127.0.0.1:18080',
        changeOrigin: true,
        xfwd: true,
        // Keep Set-Cookie on the Vite origin so SSO sessions work in the SPA.
        configure: proxy => {
          proxy.on('proxyRes', proxyRes => {
            const cookies = proxyRes.headers['set-cookie']
            if (!cookies) return
            proxyRes.headers['set-cookie'] = cookies.map(cookie => cookie.replace(/;\s*Domain=[^;]+/i, ''))
          })
        },
      },
    },
  },
  resolve: { alias: { '@': '/src' }, dedupe: ['react', 'react-dom'] },
  define: { __ENV_CONFIG_BACKEND__: envConfigBackend },
})

function compressHTML() {
  let viteConfig: ResolvedConfig
  return {
    name: 'vite-plugin-compress-html',
    configResolved(cfg: typeof viteConfig) {
      viteConfig = cfg
    },
    closeBundle() {
      spawn('bunx', ['html-minifier@>=5', '--input-dir=.', '--output-dir=.', '--preset=comprehensive'], {
        shell: false,
        env: { ...process.env },
        stdio: 'inherit',
        cwd: viteConfig.build.outDir,
      })
    },
  }
}
