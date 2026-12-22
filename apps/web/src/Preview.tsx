import { useEffect, useRef, useState } from 'react'
import { api } from './api'
import { sha } from './intake-api'
import { Button, Notice } from './ui'
import type { Doc, Area } from './organize'

type Props = {
  doc: Doc
  base: string
  signal: AbortSignal
  locate?: (x: number, y: number) => void
  related?: Area[]
  area: Area
  change: (r: Area) => void
  editable: boolean
  lost: () => void
}

export function Preview({
  doc,
  base,
  signal,
  area,
  related,
  locate,
  change,
  editable,
  lost,
}: Props) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const [blob, setBlob] = useState<Blob>()
  const [error, setError] = useState('')
  const [pages, setPages] = useState(0)
  const [zoom, setZoom] = useState(100)
  const [ready, setReady] = useState(false)
  const start = useRef<number[] | null>(null)
  const [x, y, w, h] = area.box
  useEffect(() => {
    let live = true
    setBlob(undefined)
    setError('')
    const path =
      base +
      '/submissions/' +
      doc.submission_id +
      '/items/' +
      doc.id +
      '/original?file_version_id=' +
      doc.file_version_id
    api<Blob>(path, { signal, binary: true, active: true })
      .then(async (raw) => {
        if (!live || signal.aborted) return
        if ((await sha(raw)) !== doc.sha256) throw Error('校验失败')
        if (live && !signal.aborted) setBlob(raw)
      })
      .catch((e) => {
        if (!live || signal.aborted) return
        setError('原件读取或摘要核验失败。请刷新后重试。')
        if ([401, 403, 404, 409].includes(e.status)) lost()
      })
    return () => {
      live = false
    }
  }, [doc.id, signal])
  useEffect(() => {
    let live = true
    const target = canvas.current
    if (!target || !blob) return
    let destroy: undefined | (() => void)
    setReady(false)
    setError('')
    async function render() {
      const data = await blob!.arrayBuffer()
      if (!live) return
      if (doc.original_name.toLowerCase().endsWith('.pdf')) {
        const [pdf, worker] = await Promise.all([
          import('pdfjs-dist'),
          import('pdfjs-dist/build/pdf.worker.min.mjs?url'),
        ])
        if (!live) return
        pdf.GlobalWorkerOptions.workerSrc = worker.default
        const assets = import.meta.env.DEV ? '/node_modules/pdfjs-dist/' : '/pdf-assets/'
        const task = pdf.getDocument({
          data,
          enableXfa: false,
          useWasm: false,
          cMapUrl: assets + 'cmaps/',
          cMapPacked: true,
          standardFontDataUrl: assets + 'standard_fonts/',
        })
        destroy = () => void task.destroy()
        const file = await task.promise
        if (!live) return
        setPages(file.numPages)
        const page = await file.getPage(area.page)
        if (!live) return
        const size = page.getViewport({ scale: 1 })
        const v = page.getViewport({ scale: Math.min(1800 / size.width, 3000 / size.height) })
        target!.width = v.width
        target!.height = v.height
        await page.render({
          canvas: target!,
          viewport: v,
          annotationMode: pdf.AnnotationMode.DISABLE,
        }).promise
      } else {
        const bmp = await createImageBitmap(blob!, { imageOrientation: 'from-image' })
        if (!live) {
          bmp.close()
          return
        }
        setPages(1)
        const s = Math.min(1, 2400 / bmp.width, 5000 / bmp.height)
        target!.width = bmp.width * s
        target!.height = bmp.height * s
        target!.getContext('2d')!.drawImage(bmp, 0, 0, target!.width, target!.height)
        bmp.close()
      }
      if (live && !signal.aborted) setReady(true)
    }
    render().catch(() => {
      if (live) setError('无法显示指定页。请检查文件和位置。')
    })
    return () => {
      live = false
      destroy?.()
      target.width = 0
      target.height = 0
    }
  }, [blob, area.page])
  const region = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!ready || editable || w * h >= 1) return
    const el = region.current
    const scroller = el?.parentElement?.parentElement
    if (el && scroller) {
      scroller.scrollTop = el.offsetTop - (scroller.clientHeight - el.offsetHeight) / 2
      scroller.scrollLeft = el.offsetLeft - (scroller.clientWidth - el.offsetWidth) / 2
    }
  }, [ready, x, y, w, h, editable, zoom])
  const point = (e: React.PointerEvent) => {
    const r = e.currentTarget.getBoundingClientRect()
    return [(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height].map((v) =>
      Math.min(1, Math.max(0, v)),
    )
  }
  const move = (e: React.PointerEvent) => {
    if (!start.current) return
    const [a, b] = start.current,
      [c, d] = point(e)
    change({
      page: area.page,
      box: [Math.min(a, c), Math.min(b, d), Math.abs(a - c), Math.abs(b - d)],
    })
  }
  return (
    <div className="min-w-0">
      <div className="mb-3 flex flex-wrap items-center gap-3 text-xs">
        <Button
          disabled={area.page <= 1}
          onClick={() => change({ page: area.page - 1, box: [0, 0, 1, 1] })}
        >
          上一页
        </Button>
        <strong>
          第 {area.page} / {pages || '…'} 页
        </strong>
        <Button
          disabled={area.page >= pages}
          onClick={() => change({ page: area.page + 1, box: [0, 0, 1, 1] })}
        >
          下一页
        </Button>
        <select
          className="p-2"
          value={zoom}
          aria-label="预览比例"
          onChange={(e) => setZoom(+e.target.value)}
        >
          {[75, 100, 150, 200, 300].map((n) => (
            <option key={n} value={n}>
              {n}%
            </option>
          ))}
        </select>
        {editable && (
          <button className="text-teal" onClick={() => change({ ...area, box: [0, 0, 1, 1] })}>
            选择整页
          </button>
        )}
      </div>
      {error ? (
        <Notice tone="red">{error}</Notice>
      ) : (
        !ready && <div role="status">正在核对原件…</div>
      )}
      <div className="review-canvas max-h-[67vh] overflow-auto rounded-lg border border-line bg-canvas p-3">
        <div
          className="relative mx-auto bg-white shadow-sm"
          style={{ width: zoom + '%', visibility: ready ? 'visible' : 'hidden' }}
        >
          <canvas
            ref={canvas}
            aria-label="原件预览"
            className={'block w-full ' + (editable ? 'cursor-crosshair touch-none' : '')}
            onPointerDown={(e) => {
              if (locate) {
                const [x, y] = point(e)
                locate(x, y)
              }
              if (editable) {
                e.currentTarget.setPointerCapture(e.pointerId)
                start.current = point(e)
              }
            }}
            onPointerMove={move}
            onPointerUp={(e) => {
              move(e)
              start.current = null
            }}
            onPointerCancel={() => {
              start.current = null
            }}
          />
          {related
            ?.filter((a) => a.page === area.page)
            .map(({ box: [x, y, w, h] }, i) => (
              <div
                key={i}
                data-testid="related-region"
                className="pointer-events-none absolute border border-teal bg-teal/15"
                style={{
                  left: x * 100 + '%',
                  top: y * 100 + '%',
                  width: w * 100 + '%',
                  height: h * 100 + '%',
                }}
              />
            ))}
          <div
            ref={region}
            data-testid="region"
            className="pointer-events-none absolute border-2 border-amber-600 bg-amber-300/25"
            style={{
              left: x * 100 + '%',
              top: y * 100 + '%',
              width: w * 100 + '%',
              height: h * 100 + '%',
              opacity: w === 1 && h === 1 ? 0 : 1,
            }}
          />
        </div>
      </div>
      <p className="mt-2 text-xs text-muted">
        {editable ? '在原件上拖动框选文字区域，或选择整页。' : '只读原件'}　
        {ready ? '已校验 SHA-256' : ''}
      </p>
    </div>
  )
}
