import { createRoot } from 'react-dom/client'
import { flushSync } from 'react-dom'
import type { ReactNode } from 'react'
import { api, Failure, initial, type Filters, type Listing, type Session } from './api'
import { Login } from './Login'
import { leavePortal } from './AgentPortal'
import { loadDetails, type Options } from './case-api'
import { Workbench } from './Workbench'
import { forgetList, lastList } from './list-memory'
import { Button } from './ui'
import './index.css'

const root = createRoot(document.getElementById('root')!)
const channel = new BroadcastChannel('caseaxis-auth')
let scope = new AbortController()
let expire = 0
let protectedPage = false

function display(element: ReactNode) {
  flushSync(() => root.render(element))
}

function clear() {
  clearTimeout(expire)
  scope.abort()
  scope = new AbortController()
  protectedPage = false
  display(
    <main className="grid min-h-screen place-items-center text-muted" role="status">
      正在核对身份…
    </main>,
  )
  return scope.signal
}

function editingDraft() {
  // 全案核查和模拟法庭在焦点恢复时自行复核身份、材料权限和工作区版本。
  return !!document.querySelector('[data-drop="files"], input[type=file], textarea, [data-directory-progress], [data-case-conflicts], [data-mock-court]')
}

function navigate(path: string, filters = initial, notice = '') {
  if (location.pathname + location.search !== path) history.pushState(null, '', path)
  void load(true, filters, false, notice)
}

function errorPage(error: Failure) {
  clear()
  display(
    <main className="grid min-h-screen place-items-center p-6">
      <section className="rounded-xl border border-line bg-white p-8">
        <h1 className="mb-3 text-xl font-bold" role="alert">
          {error.message}
        </h1>
        {error.rid && <p className="mb-5 break-all text-muted">请求号 {error.rid}</p>}
        <Button tone="primary" onClick={() => void load()}>
          重试
        </Button>
      </section>
    </main>,
  )
}

async function login(message = '') {
  forgetList()
  const signal = clear()
  history.replaceState(null, '', '/login')
  try {
    const { csrf_token: token } = await navigator.locks.request('caseaxis-login', { signal }, () =>
      api<{ csrf_token: string }>('/auth/bootstrap', { signal }),
    )
    if (signal.aborted) return
    function form(busy = false) {
      if (signal.aborted) return
      display(
        <Login
          message={message}
          busy={busy}
          submit={async (body) => {
            message = ''
            form(true)
            try {
              await api('/auth/login', { body, token, signal })
              if (signal.aborted) return
              channel.postMessage('changed')
              history.replaceState(null, '', '/cases')
              void load()
            } catch (err) {
              if (signal.aborted) return
              const failure = err as Failure
              if (failure.status === 503) return void load()
              if (failure.status === 403) return void login('登录页已过期，请重新输入。')
              message = failure.status === 401 ? '账号或密码错误，请重试。' : failure.message
              form()
            }
          }}
        />,
      )
    }
    form()
  } catch (err) {
    if (!signal.aborted) errorPage(err as Failure)
  }
}

async function logout(user: Session) {
  forgetList()
  const signal = clear()
  channel.postMessage('clear')
  try {
    await leavePortal()
    await api('/auth/logout', { token: user.csrf_token, signal })
    if (signal.aborted) return
    channel.postMessage('changed')
    void login()
  } catch (err) {
    if (!signal.aborted) {
      channel.postMessage('changed')
      if ((err as Failure).status === 401) void login()
      else void load(false, initial, true)
    }
  }
}

async function load(
  active = false,
  filters: Filters = initial,
  uncertainLogout = false,
  notice = '',
) {
  const signal = clear()
  try {
    const user = await api<Session>('/auth/session', { signal })
    if (signal.aborted) return
    if (uncertainLogout) {
      errorPage(new Failure(503, '退出未完成，请重试后再次退出。'))
      return
    }
    if (!/^\/cases(\/[^/]+)?$/.test(location.pathname)) history.replaceState(null, '', '/cases')
    const path = location.pathname
    const options = await api<Options>('/case-options', { signal })
    const props = {
      user,
      filters,
      signal,
      options,
      notice,
      open: navigate,
      logout: () => void logout(user),
    }
    let content: ReactNode
    try {
      if (path === '/cases') {
        const memory = lastList(user)
        if (!active && memory?.path === path + location.search) {
          filters = memory.filters
          props.filters = filters
          memory.restore = true
        }
        const params = new URLSearchParams()
        if (new URLSearchParams(location.search).get('view') === 'trash') params.set('trash', 'true')
        for (const [key, val] of Object.entries(filters)) if (val) params.set(key, val)
        const list = await api<Listing>('/cases?' + params, { active, signal })
        content = <Workbench {...props} list={list} />
      } else {
        const detail = await loadDetails(path, active, signal)
        content = <Workbench {...props} detail={detail} />
      }
    } catch (err) {
      if ((err as Failure).status !== 404) throw err
      content = <Workbench {...props} missing />
    }
    if (signal.aborted) return
    protectedPage = true
    const delay = Date.parse(user.expires_at) - Date.now() + 1100
    expire = window.setTimeout(() => void load(), Math.max(1500, delay))
    display(content)
  } catch (err) {
    if (signal.aborted) return
    const failure = err as Failure
    if (failure.status === 401) void login()
    else errorPage(failure)
  }
}

channel.onmessage = (e) => {
  forgetList()
  clear()
  if (e.data !== 'clear') void load()
}
window.addEventListener('popstate', () => void load())
window.addEventListener('pagehide', clear)
window.addEventListener('pageshow', (e) => {
  if (e.persisted) void load()
})
document.addEventListener('visibilitychange', () => {
  if (document.hidden) {
    if ((protectedPage || location.pathname !== '/login') && !editingDraft()) clear()
  } else if (location.pathname !== '/login' && !editingDraft()) void load()
})
window.addEventListener('focus', () => {
  if (protectedPage && !editingDraft()) void load()
})
void load()
