import { useEffect, useRef, useState, type ReactNode } from 'react'
import './review.css'

export type ReviewControls = {
  source: HTMLDivElement | null
  actions: HTMLDivElement | null
  freeze: (v: boolean) => void
  after: (receipt: string, pending: boolean) => void
}

function Split({ right = false }: { right?: boolean }) {
  const [width, setWidth] = useState(right ? 36 : 21)
  const resize = (node: HTMLElement, n: number) => {
    const w = Math.max(right ? 30 : 17, Math.min(right ? 43 : 28, n))
    node.parentElement!.style.setProperty(right ? '--right' : '--left', w + '%')
    setWidth(w)
  }
  return (
    <div
      className="review-grip"
      role="separator"
      tabIndex={0}
      aria-label={right ? '核验栏宽度' : '材料栏宽度'}
      aria-orientation="vertical"
      aria-valuenow={Math.round(width)}
      aria-valuemin={right ? 30 : 17}
      aria-valuemax={right ? 43 : 28}
      onPointerDown={(e) => e.currentTarget.setPointerCapture(e.pointerId)}
      onPointerMove={(e) => {
        const node = e.currentTarget
        if (!node.hasPointerCapture(e.pointerId)) return
        const r = node.parentElement!.getBoundingClientRect()
        resize(node, (100 * (right ? r.right - e.clientX : e.clientX - r.left)) / r.width)
      }}
      onKeyDown={(e) => {
        if (!['ArrowLeft', 'ArrowRight'].includes(e.key)) return
        e.preventDefault()
        resize(e.currentTarget, width + ((e.key === 'ArrowLeft') === right ? 1 : -1))
      }}
    />
  )
}

export function Desk({
  list,
  children,
  footer,
  controls,
  fallback,
  name,
}: {
  list: ReactNode
  children: ReactNode
  footer: ReactNode
  controls: (v: HTMLDivElement | null) => void
  fallback: ReactNode
  name: string
}) {
  const pane = useRef<HTMLDivElement>(null)
  const [expanded, expand] = useState(false)
  const prior = useRef(0)
  useEffect(() => {
    const el = pane.current!
    function changed() {
      expand(document.fullscreenElement === el)
      if (!document.fullscreenElement)
        requestAnimationFrame(() => {
          el.scrollTop = prior.current
        })
    }
    document.addEventListener('fullscreenchange', changed)
    return () => document.removeEventListener('fullscreenchange', changed)
  }, [])
  return (
    <div className="review-shell">
      <div className="review-desk" data-testid="review-desk">
        <aside aria-label="材料列表">{list}</aside>
        <Split />
        <div className="review-reader" ref={pane}>
          <div className="sticky top-0 z-10 flex items-center gap-2 bg-white border-b border-line pb-2 mb-3">
            <strong className="truncate flex-1" title={name}>
              {name || '只读原件'}
            </strong>
            <button
              className="text-teal font-semibold"
              onClick={() => {
                if (expanded) void document.exitFullscreen()
                else {
                  prior.current = pane.current!.scrollTop
                  void pane
                    .current!.requestFullscreen()
                    .catch(() => window.alert('当前窗口不支持全屏。'))
                }
              }}
            >
              {expanded ? '退出全屏' : '全屏'}
            </button>
          </div>
          <div ref={controls} />
          {fallback}
        </div>
        <Split right />
        <aside aria-label="整理与核验" key={name}>
          {children}
        </aside>
      </div>
      <div className="flex items-center gap-2 flex-wrap px-3 py-2 border-t border-line">
        {footer}
      </div>
    </div>
  )
}
