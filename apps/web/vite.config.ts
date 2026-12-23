import { cpSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parseEnv } from 'node:util'
import { defineConfig, type ProxyOptions } from 'vite'
import tailwind from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ command }) => {
  const base = { plugins: [react(), tailwind()], envDir: false as const }
  if (command === 'build')
    return {
      ...base,
      plugins: [
        ...base.plugins,
        {
          name: 'copy-local-pdf-assets',
          writeBundle() {
            for (const name of ['cmaps', 'standard_fonts'])
              cpSync(
                resolve(import.meta.dirname, 'node_modules/pdfjs-dist', name),
                resolve(import.meta.dirname, 'dist/pdf-assets', name),
                { recursive: true },
              )
          },
        },
      ],
    }
  const local = (file: string) => readFileSync(resolve(import.meta.dirname, '../../.local', file))
  const cfg = parseEnv(local('caseaxis.env').toString())
  // 日常服务只连固定回环端口。隔离浏览器测试另用临时端口。
  const db = process.env.CASEAXIS_DB
  const labPort = db === 'caseaxis' ? 18480 :
    db?.startsWith('caseaxis_test_') ? Number(process.env.CASEAXIS_TEST_AGENT_PORT) : 0
  const portal: Record<string, ProxyOptions> = {}
  if (labPort && !process.env.CASEAXIS_AGENT_LAB) {
    const id = '[0-9a-f-]{36}'
    const runs = 'agent-runs(?:/' + id + '(?:/(?:decision|review))?)?'
    const events = 'ai-runs/' + id + '/(?:events|cancel|resume)'
    const routes = [
      'auth/(?:bootstrap|login|session|logout)', 'case-options', 'cases[?]q=YH-2026-001',
      'cases/' + id + '/(?:' + runs + '|' + events + ')',
    ]
    portal['^/agent-lab/api/v1/(?:' + routes.join('|') + ')$'] = {
      target: 'http://127.0.0.1:' + labPort,
      rewrite: path => path.slice('/agent-lab'.length),
      cookiePathRewrite: '/agent-lab/api/v1',
      configure(proxy) {
        proxy.on('proxyReq', req => {
          req.removeHeader('referer')
          const cookie = String(req.getHeader('cookie') || '').split(/;\s*/)
            .find(value => value.startsWith('caseaxis_agent_sid='))
          if (cookie) req.setHeader('cookie', cookie)
          else req.removeHeader('cookie')
        })
      },
    }
  }
  return {
    ...base,
    define: { 'import.meta.env.VITE_AGENT_PORTAL': JSON.stringify(!!Object.keys(portal).length) },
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
      proxy: {
        ...portal,
        '/api/v1/': {
          target: 'http://127.0.0.1:' + (process.env.CASEAXIS_TEST_PORT || cfg.API_PORT),
          configure(proxy) {
            if (!Object.keys(portal).length) return
            proxy.on('proxyRes', (res, req) => {
              if (res.statusCode !== 200 || !['/api/v1/auth/login', '/api/v1/auth/logout'].includes(req.url || '')) return
              res.headers['set-cookie'] = [...(res.headers['set-cookie'] || []),
                'caseaxis_agent_sid=; Max-Age=0; Path=/agent-lab/api/v1; Secure; HttpOnly; SameSite=Lax']
            })
          },
        },
      },
    },
  }
})
