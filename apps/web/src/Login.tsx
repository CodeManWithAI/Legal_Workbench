import { useState, type FormEvent } from 'react'
import { Brand, Notice } from './ui'

function Courthouse() {
  return (
    <svg
      className="architecture"
      viewBox="0 0 600 375"
      fill="none"
      aria-hidden="true"
      stroke="currentColor"
    >
      <circle cx="300" cy="186" r="165" strokeDasharray="3 6" opacity=".5" />
      <circle cx="300" cy="186" r="146" opacity=".24" />
      <path
        d="M300 0v360M50 159h500M83 340h434M99 88v266M501 88v266"
        opacity=".3"
        strokeDasharray="6 4"
      />
      <path d="M88 143 300 55l212 88v9H88zM118 141l182-75 182 75zM105 157h390v10H105zM111 171h378M111 176h378" />
      <path
        d="M285 116h30m-15-30v40m-32-25 32-7 32 7m-64 0-12 19h24zM332 101l-12 19h24zM289 126h22"
        stroke="#efab88"
        strokeWidth="1.6"
      />
      {[122, 187, 252, 317, 382, 447].map((x) => (
        <g key={x} transform={'translate(' + x + ',180)'}>
          <path d="M-4 0h39l-4 8H0zM2 12h27l2 115H0zM-3 131h37v6H-3zM-6 141h43" />
          {[6, 12, 19, 25].map((p) => (
            <path key={p} d={'M' + p + ' 14v110'} opacity=".6" />
          ))}
        </g>
      ))}
      <path d="M100 324h400v6H100zM88 330h424v7H88zM75 337h450v7H75zM30 345h540M171 352h258" />
    </svg>
  )
}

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
      <div className="frontispiece">
        <Brand />
        <div className="mt-12 mb-auto lg:mt-[10vh]">
          <p className="mb-4 flex items-center gap-3 text-xs tracking-[.25em] text-[#b5cfc8]">
            <span className="h-px w-8 bg-[#da8068]" />
            CASEAXIS
          </p>
          <h2 className="font-editorial text-[clamp(28px,3.2vw,50px)] font-bold tracking-wider">
            法律诉讼工作台
          </h2>
        </div>
        <Courthouse />
      </div>
      <div className="grid place-items-center bg-paper px-6 py-10">
        <section className="w-full max-w-[385px]">
          <h1 className="font-editorial text-[32px] font-bold">登录案轴</h1>
          <p className="mt-2 mb-7 leading-6 text-muted">使用律所账号和密码进入我的案件。</p>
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
            </button>
          </form>
        </section>
      </div>
    </main>
  )
}
