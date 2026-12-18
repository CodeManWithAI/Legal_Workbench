import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parseEnv } from 'node:util'
import { defineConfig } from 'vite'
import tailwind from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ command }) => {
  const base = { plugins: [react(), tailwind()], envDir: false as const }
  if (command === 'build') return base
  const local = (file: string) => readFileSync(resolve(import.meta.dirname, '../../.local', file))
  const cfg = parseEnv(local('caseaxis.env').toString())
  return {
    ...base,
    server: {
      host: '127.0.0.1',
      port: Number(cfg.WEB_PORT),
      strictPort: true,
      cors: false,
      https: { key: local('localhost.key'), cert: local('localhost.cer') },
      headers: {
        'Cache-Control': 'no-store',
        'Referrer-Policy': 'no-referrer',
        'X-Frame-Options': 'DENY',
      },
      proxy: { '/api/v1/': 'http://127.0.0.1:' + (process.env.CASEAXIS_TEST_PORT || cfg.API_PORT) },
    },
  }
})
