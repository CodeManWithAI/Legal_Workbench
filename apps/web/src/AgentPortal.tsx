import { useEffect, useState } from 'react'
import { api, Failure, type Listing, type Session } from './api'
import type { Context, Options } from './case-api'
import { AgentRuns } from './AgentRuns'
import { Button, Notice, Section } from './ui'

const sample = 'YH-2026-001'
const activeLab = 'caseaxis:portal-active'
type Access = { user: Session; options: Options; path: string }

export async function leavePortal() {
  if (!import.meta.env.VITE_AGENT_PORTAL || !localStorage.getItem(activeLab)) return
  const opts = { lab: true, signal: AbortSignal.timeout(2500) }
  try {
    const user = await api<Session>('/auth/session', opts)
    await api('/auth/logout', { ...opts, token: user.csrf_token })
  } catch {
    // 演练离线时仍须退出日常账号。日常登录和退出响应另行清除浏览器的演练凭据。
  } finally {
    localStorage.removeItem(activeLab)
  }
}

export function AgentPortal({ ctx }: { ctx: Context }) {
  const [access, setAccess] = useState<Access>()
  const [error, setError] = useState('')
  const [login, setLogin] = useState(false)
  const [busy, setBusy] = useState(false)
  const [attempt, retry] = useState(0)
  const signal = ctx.signal
  const opts = { signal, lab: true }
  useEffect(() => {
    const local = new AbortController()
    const read = { lab: true, signal: AbortSignal.any([signal, local.signal]) }
    let timer: number | undefined
    async function load() {
      setError('')
      setAccess(undefined)
      setLogin(false)
      try {
        const user = await api<Session>('/auth/session', read)
        if (read.signal.aborted) return
        localStorage.setItem(activeLab, '1')
        const options = await api<Options>('/case-options', read)
        if (!options.agent_lab) throw new Failure(503, '演练服务未启用。')
        const list = await api<Listing>('/cases?q=' + sample, read)
        if (read.signal.aborted) return
        const item = list.items.find(c => c.case_no === sample && c.actions.includes('manage'))
        setAccess({ user, options, path: item ? '/cases/' + item.id : '' })
        timer = window.setTimeout(() => retry(n => n + 1),
          Math.max(1000, Date.parse(user.expires_at) - Date.now()))
      } catch (e) {
        if (read.signal.aborted) return
        if (e instanceof Failure && e.status === 401) setLogin(true)
        else setError('无法连接独立演练服务。请启动 Docker Desktop 和智能体演练后重试。')
      }
    }
    void load()
    return () => { local.abort(); clearTimeout(timer) }
  }, [signal, attempt])

  async function authenticate(password?: string) {
    setBusy(true)
    setError('')
    try {
      if (access) {
        await api('/auth/logout', { ...opts, token: access.user.csrf_token })
        localStorage.removeItem(activeLab)
      } else {
        const { csrf_token } = await api<Pick<Session, 'csrf_token'>>('/auth/bootstrap', opts)
        await api('/auth/login', {
          ...opts, token: csrf_token, body: { login_key: 'lead', password },
        })
      }
      retry(n => n + 1)
    } catch (e) {
      if (e instanceof Failure && e.status === 401) {
        if (access) retry(n => n + 1)
        else setError('演练密码不正确，请使用独立演练账号的密码。')
      } else setError('未能完成身份核验，请检查演练服务后重试。')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="grid min-w-0 gap-4">
      <Section title="智能体演练" sub="仅使用合成案件 YH-2026-001，不读取当前案件材料。"
        action={access && <Button disabled={busy} onClick={() => void authenticate()}>退出演练</Button>}>
        {login && (
          <form className="flex flex-wrap items-end gap-3" onSubmit={e => {
            e.preventDefault()
            const form = e.currentTarget
            const password = String(new FormData(form).get('lab-password'))
            form.reset()
            void authenticate(password)
          }}>
            <label className="grid gap-1 text-sm">演练主办 lead 的独立密码
              <input className="min-h-11 rounded-lg border border-line px-3" required
                autoComplete="off" name="lab-password" type="password" disabled={busy} />
            </label>
            <Button tone="primary" type="submit" disabled={busy}>进入演练</Button>
          </form>
        )}
        {error && <div role="alert" className="grid gap-3">
          <Notice>{error}</Notice>
          {!login && !access && <div>请双击工程目录的「启动智能体演练.bat」，就绪后
            <Button onClick={() => retry(n => n + 1)}>重试连接</Button>
          </div>}
        </div>}
        {!access && !login && !error && <p role="status">正在连接独立演练服务…</p>}
        {access && (access.path
          ? <p>演练身份 · {access.user.display_name}　完成后请退出演练。</p>
          : <Notice>未找到可管理的合成案件，请核对演练主办权限。</Notice>)}
      </Section>
      {access?.path && <AgentRuns lab path={access.path}
        ctx={{ user: access.user, options: access.options, signal, open: ctx.open }} />}
    </div>
  )
}
