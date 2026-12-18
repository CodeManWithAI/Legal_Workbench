import type { ReactNode } from 'react'
const panel = 'rounded-xl border border-line bg-white shadow-sm'
export function Button({
  children,
  onClick,
  tone = 'plain',
  disabled = false,
  type = 'button',
}: {
  children: ReactNode
  onClick?: () => void
  tone?: 'plain' | 'primary' | 'danger'
  disabled?: boolean
  type?: 'button' | 'submit'
}) {
  const skin = {
    plain: 'border-line bg-white hover:bg-canvas',
    primary: 'border-teal bg-teal text-white hover:bg-[#14564f]',
    danger: 'border-rust bg-rust text-white hover:bg-[#96291f]',
  }
  return (
    <button
      type={type}
      disabled={disabled}
      onClick={onClick}
      className={`inline-flex min-h-11 items-center justify-center gap-1.5 rounded-lg border px-3.5 font-medium ${skin[tone]} disabled:cursor-not-allowed disabled:opacity-55`}
    >
      {children}
    </button>
  )
}
export function Badge({
  children,
  tone = 'neutral',
}: {
  children: ReactNode
  tone?: 'neutral' | 'green' | 'amber' | 'red'
}) {
  const skin = {
    neutral: 'bg-[#e0e6e2] text-[#405652]',
    green: 'bg-[#d5e9e4] text-[#145e56]',
    amber: 'bg-[#f4e6c5] text-[#674707]',
    red: 'bg-[#f4ddd7] text-[#8a261c]',
  }
  return (
    <span className={`inline-flex rounded-[5px] px-2 py-0.5 text-xs leading-4 ${skin[tone]}`}>
      {children}
    </span>
  )
}
export function Notice({
  children,
  tone = 'amber',
}: {
  children: ReactNode
  tone?: 'amber' | 'green' | 'red'
}) {
  return (
    <div
      className={`rounded-lg px-3.5 py-3 ${tone === 'amber' ? 'bg-[#f3e7c7] text-[#5d410d]' : tone === 'red' ? 'bg-[#f4ddd7] text-[#852c21]' : 'bg-[#d8ebe5] text-[#154f47]'}`}
    >
      {children}
    </div>
  )
}
export function Heading({ title, sub, action }: { title: string; sub: ReactNode; action?: ReactNode }) {
  return (
    <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
      <div className="min-w-0">
        <h1 className="font-editorial text-2xl font-extrabold leading-[1.45] break-words">{title}</h1>
        <div className="mt-1 leading-6 text-muted">{sub}</div>
      </div>
      {action}
    </div>
  )
}
export function Section({
  title,
  sub,
  children,
  action,
}: {
  title: string
  sub?: string
  children: ReactNode
  action?: ReactNode
}) {
  return (
    <section className={`${panel} p-4 sm:p-5`}>
      <div className="mb-4 flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="font-editorial text-lg font-bold">{title}</h2>
          {sub && <p className="mt-1 text-muted">{sub}</p>}
        </div>
        {action}
      </div>
      {children}
    </section>
  )
}
export function Empty({ children }: { children: ReactNode }) {
  return (
    <div className="rounded-lg border border-dashed border-line px-4 py-9 text-center text-muted">
      {children}
    </div>
  )
}
export function Brand() {
  return (
    <div className="flex items-center gap-3 text-white">
      <svg aria-hidden="true" width="34" height="44" viewBox="0 0 34 44" fill="none">
        <rect x="1" y="6" width="32" height="32" rx="5" stroke="white" strokeWidth="2" />
        <path d="M17 1v42" stroke="#d64c3e" strokeWidth="1.5" />
        <path d="M7 17h20M7 24h20M7 31h20" stroke="white" strokeWidth="1.8" />
      </svg>
      <span>
        <span className="block font-editorial text-[21px] leading-6 font-extrabold">案轴</span>
        <span className="text-xs tracking-[.12em] text-[#b9ceca]">CASEAXIS</span>
      </span>
    </div>
  )
}
