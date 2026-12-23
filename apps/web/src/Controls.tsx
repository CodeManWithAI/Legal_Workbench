import { useEffect, useRef, type ReactNode } from 'react'

export function Modal({
  title,
  children,
  close,
}: {
  title: string
  children: ReactNode
  close: () => void
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const dialog = ref.current
    const opener = document.activeElement
    dialog?.showModal()
    return () => {
      dialog?.close()
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus()
    }
  }, [])
  return (
    <dialog
      ref={ref}
      aria-labelledby="dialog-heading"
      onCancel={(e) => {
        e.preventDefault()
        close()
      }}
      className="fixed inset-0 m-auto max-h-[92dvh] w-[calc(100%-2rem)] max-w-xl overflow-auto rounded-2xl border border-line bg-white p-5 text-ink shadow-2xl backdrop:bg-pine/55 sm:p-7"
    >
      <div className="mb-5 flex items-center justify-between gap-3">
        <h2 id="dialog-heading" className="font-editorial text-xl font-bold">
          {title}
        </h2>
        <button
          type="button"
          aria-label="关闭弹窗"
          onClick={close}
          className="grid size-10 place-items-center rounded-lg text-xl text-muted hover:bg-paper"
        >
          ×
        </button>
      </div>
      {children}
    </dialog>
  )
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="grid min-w-0 gap-1.5 font-medium">
      {label}
      {children}
    </label>
  )
}

export const tabs = [
  '案件概览',
  '案件信息',
  '团队与权限',
  '操作记录',
  '证据收件',
  '证据材料库',
] as const
export type Tab = (typeof tabs)[number] | '法律检索' | '智能体运行'

export function Tabs({
  tab,
  change,
  library,
}: {
  library?: boolean
  tab: Tab
  change: (t: Tab) => void
}) {
  return (
    <nav
      aria-label="案件视图"
      className="mb-5 flex gap-4 overflow-auto border-b border-line sm:gap-7"
    >
      {tabs
        .filter((t) => library || t !== tabs[5])
        .map((t) => (
          <button
            key={t}
            type="button"
            onClick={() => change(t)}
            aria-current={tab === t ? 'page' : undefined}
            className={
              'min-h-12 shrink-0 border-b-2 px-0.5 text-[13px] sm:text-sm ' +
              (tab === t
                ? 'border-teal font-bold text-teal'
                : 'border-transparent text-muted hover:text-teal')
            }
          >
            {t}
          </button>
        ))}
    </nav>
  )
}
