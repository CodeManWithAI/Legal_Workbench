import { useEffect, useRef, useState } from 'react'
import { api } from './api'
import type { Context } from './case-api'
import { sha } from './intake-api'
import type { Doc } from './organize'
import { media, positionLabel, type Position } from './parsing'
import type { readOriginal } from './structured'
import { Button, Notice } from './ui'

type Props = {
  doc: Doc
  base: string
  ctx: Context
  location?: Position
  quote?: string
  passage?: Position[]
  lost: () => void
}
export function ParsedSource(props: Props) {
  const { doc, base, ctx } = props
  const back = () => ctx.open(base + '?tab=证据收件&batch=' + doc.submission_id)
  return (
    <div className="grid gap-3 min-w-0 break-words">
      {props.location && <strong>{positionLabel(props.location)}</strong>}
      {media(doc.original_name) ? (
        <Media key={doc.file_version_id} {...props} />
      ) : /\.doc$/i.test(doc.original_name) ? (
        <div className="grid gap-2">
          <Notice>旧版 Word 的结构位置来自离线转换，请下载原件复核。</Notice>
          {props.quote && <p className="whitespace-pre-wrap">转换摘录　{props.quote}</p>}
        </div>
      ) : (
        <Structure key={doc.file_version_id} {...props} />
      )}
      <div>
        <Button onClick={back}>前往回执下载原件</Button>
      </div>
    </div>
  )
}
function Structure({ doc, base, ctx, location, lost }: Props) {
  const [reader, setReader] = useState<ReturnType<typeof readOriginal>>()
  const [error, setError] = useState(false)
  useEffect(() => {
    if (!location) return
    const c = new AbortController()
    const signal = AbortSignal.any([ctx.signal, c.signal])
    const path =
      base +
      '/submissions/' +
      doc.submission_id +
      '/items/' +
      doc.id +
      '/original?file_version_id=' +
      doc.file_version_id
    async function read() {
      const blob = await api<Blob>(path, { signal, active: true, binary: true })
      if (signal.aborted) return
      if ((await sha(blob)) !== doc.sha256) throw Error()
      const { readOriginal } = await import('./structured')
      const bytes = new Uint8Array(await blob.arrayBuffer())
      if (signal.aborted) return
      const lookup = readOriginal(doc.original_name, bytes)
      setReader(() => lookup)
    }
    void read().catch((e) => {
      if (signal.aborted) return
      if ([401, 403, 404, 409, 412].includes(e.status)) lost()
      else setError(true)
    })
    return () => c.abort()
  }, [doc.file_version_id, ctx.signal, !!location])
  if (!location) return <Notice>从下方标注或「解析与复核」选择片段，核对原件位置。</Notice>
  if (error) return <Notice>读取或校验失败，请在回执中核对只读原件。</Notice>
  if (!reader) return <p role="status">正在核对原件…</p>
  try {
    const excerpt = reader(location)
    return (
      <>
        <div className="max-h-80 overflow-auto rounded-lg bg-paper whitespace-pre-wrap p-3">
          <p className="text-muted">{excerpt.before}</p>
          <mark className="block rounded bg-amber-100 my-2 p-2" data-testid="source-text">
            {excerpt.original}
          </mark>
          <p className="text-muted">{excerpt.after}</p>
        </div>
        <small className="text-muted">已校验 SHA-256 · 原件内容摘录，表格显示存储值。</small>
      </>
    )
  } catch {
    return <Notice>此处无法可靠定位，请通过回执查看对应原件。</Notice>
  }
}

function Media({ doc, base, ctx, location: p, passage }: Props) {
  const ref = useRef<HTMLMediaElement | null>(null)
  const [error, setError] = useState(false)
  const [time, setTime] = useState(0)
  const until = useRef<number | undefined>(undefined)
  const video = /\.mp4$/i.test(doc.original_name)
  const start = (p?.start_ms || 0) / 1000
  const end = (p?.end_ms ?? Infinity) / 1000
  const common = {
    controls: true,
    controlsList: 'nodownload',
    className: 'block w-full',
    onLoadedMetadata: () => {
      if (ref.current && start < ref.current.duration) ref.current.currentTime = start
    },
    onTimeUpdate: () => {
      const node = ref.current
      setTime(node?.currentTime ?? 0)
      if (node && until.current != null && node.currentTime >= until.current) {
        node.pause()
        const boundary = until.current
        until.current = undefined
        if (boundary < node.duration && node.currentTime > boundary) node.currentTime = boundary
      }
    },
    onError: () => setError(true),
    ref: (node: HTMLMediaElement | null) => {
      ref.current = node
    },
  }
  useEffect(() => {
    const node = ref.current!
    node.src =
      '/api/v1' +
      base +
      '/parsing/items/' +
      doc.id +
      '/media?file_version_id=' +
      doc.file_version_id
    const stop = () => {
      node.pause()
      node.removeAttribute('src')
      node.load()
    }
    ctx.signal.addEventListener('abort', stop, { once: true })
    return () => {
      ctx.signal.removeEventListener('abort', stop)
      stop()
    }
  }, [doc.file_version_id, ctx.signal])
  useEffect(() => {
    until.current = undefined
    if (ref.current && ref.current.readyState && start < ref.current.duration) {
      ref.current.pause()
      ref.current.currentTime = start
    }
  }, [start, end])
  return (
    <>
      <div className="relative">
        {video ? <video {...common} playsInline /> : <audio {...common} />}
        {video && p?.w && p.h && time >= start && time <= end && (
          <div
            className="pointer-events-none absolute border-2 border-amber-500 bg-amber-300/20"
            style={{
              left: (p.x || 0) * 100 + '%',
              top: (p.y || 0) * 100 + '%',
              width: p.w * 100 + '%',
              height: p.h * 100 + '%',
            }}
          />
        )}
      </div>
      {!error &&
      passage?.length &&
      passage.every(
        (x) =>
          (x.type === 'audio' || (x.type === 'video' && x.speaker)) &&
          x.start_ms != null &&
          x.end_ms != null,
      ) ? (
        <Button
          onClick={() => {
            const node = ref.current
            if (!node) return
            node.currentTime = passage[0].start_ms! / 1000
            until.current = passage[passage.length - 1].end_ms! / 1000
            void node.play().catch(() => setError(true))
          }}
        >
          回听整段 · {passage.length} 处发言
        </Button>
      ) : null}
      {error && <Notice>无法播放，请重新核对权限和原件格式。</Notice>}
      {!error && p?.start_ms != null && (
        <Button
          onClick={() => {
            if (ref.current) {
              until.current = Number.isFinite(end) ? end : undefined
              ref.current.currentTime = start
              void ref.current.play().catch(() => setError(true))
            }
          }}
        >
          从此处播放
        </Button>
      )}
    </>
  )
}
