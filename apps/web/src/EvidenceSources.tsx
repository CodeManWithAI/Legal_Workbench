import { useEffect, useState } from 'react'
import { api, Failure } from './api'
import type { Props } from './organize'
import { positionLabel, type Position } from './parsing'
import { Badge, Button, Notice } from './ui'

export type Source = {
  id: string
  item_id: string
  file_version_id: string
  name: string
  revision: number
  entry: boolean
  quote: string
  excerpt?: string
  page?: number
  box?: number[]
  location?: Position
}

export type EvidenceProps = Pick<Props, 'base' | 'ctx' | 'go' | 'data'> & { lost: () => void }

export function EvidenceSources({
  sources, workspace, verify,
}: {
  sources: Source[]
  workspace: EvidenceProps
  verify?: (signal: AbortSignal) => Promise<boolean>
}) {
  const { base, ctx, data, go, lost } = workspace
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [controller] = useState(() => new AbortController())
  useEffect(() => () => controller.abort(), [controller])

  async function locate(ref: Source) {
    if (busy) return
    const signal = AbortSignal.any([ctx.signal, controller.signal])
    setBusy(ref.id)
    setError('')
    try {
      if (verify && !await verify(signal)) {
        if (!signal.aborted) lost()
        return
      }
      if (signal.aborted) return
      const current = await api<Source>(base + '/organization/retrieval/source/' + ref.id, {
        signal, active: true,
      })
      if (signal.aborted) return
      const doc = data.items.find(d => d.id === ref.item_id)
      if (!doc || doc.file_version_id !== ref.file_version_id || current.item_id !== doc.id ||
        current.id !== ref.id || current.revision !== ref.revision ||
        current.file_version_id !== doc.file_version_id || current.quote !== ref.quote) return lost()
      if (!current.location && (!current.page || !current.box)) {
        setError('原件定位缺失，请重新核验对应片段。')
        return
      }
      go(current.item_id, {
        page: current.page ?? 1, box: current.box ?? [0, 0, 1, 1],
        location: current.location, quote: current.quote,
      })
    } catch (e) {
      if (signal.aborted) return
      if (e instanceof Failure && [401, 403, 404, 412].includes(e.status)) return lost()
      setError('暂时无法读取原件，请重试。')
    } finally {
      if (!signal.aborted) setBusy('')
    }
  }

  return (
    <div className="grid min-w-0 gap-3">
      {sources.map(ref => (
        <div key={ref.id} className="grid min-w-0 gap-2 border-t border-line pt-3 [overflow-wrap:anywhere]">
          <div className="flex flex-wrap items-center gap-2">
            <strong>{ref.name}</strong>
            <Badge tone="green">{ref.entry ? '已编目' : '已纳入 · 未编目'}</Badge>
          </div>
          <blockquote className="max-h-52 overflow-auto whitespace-pre-wrap border-l-2 border-teal pl-3 leading-6">
            {ref.excerpt ?? ref.quote}
          </blockquote>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-muted">
              {positionLabel(ref.location ?? { page: ref.page })} · 片段 v{ref.revision}
            </span>
            {/* 定位期间保留触发按钮焦点，返回时可恢复阅读位置。重复点击由 locate 拦截。 */}
            <Button disabled={!!busy && busy !== ref.id} onClick={() => void locate(ref)}>
              {busy === ref.id ? '正在定位…' : '定位原件'}
            </Button>
          </div>
        </div>
      ))}
      {error && <Notice tone="red">{error}</Notice>}
    </div>
  )
}
