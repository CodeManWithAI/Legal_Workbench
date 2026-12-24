import { useState, type FormEvent } from 'react'
import { Notice } from './ui'
import { Courthouse } from './Courthouse'

type Props = {
  busy: boolean
  message: string
  submit: (body: { login_key: string; password: string }) => void
}

export function Login({ busy, message, submit }: Props) {
  const [show, setShow] = useState(false)
  function send(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    if (busy) return
    const data = new FormData(e.currentTarget)
    submit({ login_key: String(data.get('login_key')).trim(), password: String(data.get('password')) })
  }

  return (
    <main className="gateway">
      <Courthouse />
      <div className="gateway-form">
        <section>
          <div className="form-kicker">工作台入口 <span>SECURE ACCESS</span></div>
          <h1 className="font-editorial text-[32px] font-bold">欢迎回到案轴</h1>
          <p className="mt-2 mb-7 leading-6 text-muted">使用律所账号和密码进入你的案件工作区。</p>
          {message && (
            <div className="mb-4" role="alert">
              <Notice tone="red">{message}</Notice>
            </div>
          )}
          <form className="grid gap-5" onSubmit={send}>
            <label>
              账号
              <input
                name="login_key"
                className="field mt-2"
                placeholder="请输入账号"
                autoComplete="username"
                required
                maxLength={128}
                disabled={busy}
              />
            </label>
            <div>
              <label htmlFor="password">密码</label>
              <div className="relative mt-2">
                <input
                  className="field pr-16"
                  name="password"
                  id="password"
                  type={show ? 'text' : 'password'}
                  placeholder="请输入密码"
                  autoComplete="current-password"
                  maxLength={512}
                  required
                  disabled={busy}
                />
                <button
                  className="absolute inset-y-0 right-4 text-sm text-teal"
                  type="button"
                  onClick={() => setShow(!show)}
                  disabled={busy}
                >
                  {show ? '隐藏' : '显示'}
                </button>
              </div>
            </div>
            <button
              type="submit"
              disabled={busy}
              className="mt-2 min-h-12 rounded-lg bg-teal font-bold text-white transition hover:bg-pine disabled:opacity-55"
            >
              {busy ? '登录中…' : '登录'}
              {!busy && (
                <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
                  <path d="M4 12h16m-7-7 7 7-7 7" />
                </svg>
              )}
            </button>
          </form>
          <div className="login-assurance">
            <span className="assurance-icon">✓</span>
            <div><b>本机安全登录</b><small>案件资料仅在授权工作环境中处理</small></div>
          </div>
          <div className="login-footer"><span>需要帮助？联系系统管理员</span><span>© CaseAxis</span></div>
        </section>
      </div>
    </main>
  )
}
