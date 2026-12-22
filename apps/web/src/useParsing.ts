import { useEffect, useRef, useState } from 'react'
import { api, Failure } from './api'
import { type Context } from './case-api'
import { write } from './intake-api'
import { type Doc } from './organize'
import {
  active,
  inputOf,
  type Input,
  type Health,
  type Options,
  type Result,
  type Run,
  type Save,
} from './parsing'

export type Props = {
  arrange: import('./Workflow').Organize
  focusItem: (item: string) => void
  ctx: Context
  base: string
  docs: Doc[]
  initialItem: string
  preview: boolean
  lost: () => void
}
type Snapshot = { opts: Options; health: Health; run?: Result; old?: Result }
export type Action = 'cancel' | 'resume' | 'retry' | 'reparse'
export type Plan = { inputs: Input[]; action?: Action; run?: Run; parts?: string[] }
export function useParsing({ focusItem, ctx, base, docs, initialItem, preview, lost }: Props) {
  const [snapshot, setSnapshot] = useState<Snapshot>()
  const [selected, setSelected] = useState(initialItem)
  const [version, setVersion] = useState(new URLSearchParams(location.search).get('run') || '')
  const [targetUnit, setTargetUnit] = useState(
    new URLSearchParams(location.search).get('unit') || '',
  )
  const [compare, setCompare] = useState(false)
  const [batch, setBatch] = useState(false)
  const [marked, setMarked] = useState<string[]>([])
  const [plan, setPlan] = useState<Plan>()
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [refresh, setRefresh] = useState(0)
  const [frozen, freeze] = useState(false)
  const [busy, setBusy] = useState(false)
  const loading = useRef(false)
  const autoPreview = useRef(preview)
  const intent = useRef<{ signature: string; key: string } | null>(null)
  const root = base + '/parsing'
  const reload = () => setRefresh((n) => n + 1)
  function choose(item: string, run = '', unit = '') {
    focusItem(item)
    setTargetUnit(unit)
    setSelected(item)
    setVersion(run)
    setCompare(false)
    setBatch(false)
    setPlan(undefined)
    setMessage('')
    const url = new URL(location.href)
    url.searchParams.set('parse', 'open')
    url.searchParams.set('item', item)
    if (unit) url.searchParams.set('unit', unit)
    else url.searchParams.delete('unit')
    if (run) url.searchParams.set('run', run)
    else url.searchParams.delete('run')
    const receipt = docs.find((d) => d.id === item)?.submission_id
    if (receipt) url.searchParams.set('batch', receipt)
    history.replaceState(null, '', url)
    reload()
  }
  function handle(e: unknown) {
    if (ctx.signal.aborted) return
    const err = e as Failure
    if (err.status === 401) return ctx.open('/cases')
    if ([403, 404, 412].includes(err.status)) return lost()
    setPlan(undefined)
    setError(err.message || '解析信息暂不可用，请稍后重试。')
    setSnapshot(undefined)
  }
  // 一次读取同一授权范围内的结果。切换、写入、退出时废弃在途回包。
  useEffect(() => {
    if (busy) return
    const controller = new AbortController()
    const signal = AbortSignal.any([controller.signal, ctx.signal])
    let timer: number
    async function read() {
      try {
        const opts = await api<Options>(root + '/options', { signal })
        if (!selected && opts.items.length) {
          if (!signal.aborted) choose(opts.items[0].item_id)
          return
        }
        const file = opts.items.find((i) => i.item_id === selected)
        if (
          selected &&
          (!file ||
            !docs.some((d) => d.id === selected && d.file_version_id === file.file_version_id))
        ) {
          if (!signal.aborted) lost()
          return
        }
        if (frozen) {
          if (!signal.aborted) timer = window.setTimeout(read, 10000)
          return
        }
        const target = version ? file?.runs.find((r) => r.id === version) : file?.runs[0]
        if (version && !target) {
          if (!signal.aborted) {
            choose(selected)
            setMessage('原解析版本已变化，已清除旧定位。')
          }
          return
        }
        const suffix =
          batch && target?.batch_id ? '?batch_id=' + encodeURIComponent(target.batch_id) : ''
        const result = (id?: string) =>
          id ? api<Result>(root + '/runs/' + id, { signal }) : undefined
        const [health, run, old] = await Promise.all([
          api<Health>(root + '/health' + suffix, { signal }),
          result(target?.id),
          result(compare ? target?.previous_id : undefined),
        ])
        if (signal.aborted || loading.current) return
        if (
          [run, old].some(
            (r) => r && (r.item_id !== selected || r.file_version_id !== file?.file_version_id),
          )
        ) {
          lost()
          return
        }
        setError('')
        setSnapshot({ opts, health, run, old })
        if (autoPreview.current) {
          autoPreview.current = false
          const url = new URL(location.href)
          url.searchParams.set('parse', 'open')
          history.replaceState(null, '', url)
          if (opts.enabled && opts.can_start && file?.can_start)
            setPlan({ inputs: [inputOf(file)] })
          else setMessage('已核对来源。当前不具备启动条件，请检查服务与材料状态。')
        }
        const pending = opts.items.some((i) => i.runs.some(active))
        timer = window.setTimeout(read, pending ? 2500 : 10000)
      } catch (e) {
        if (signal.aborted || loading.current) return
        if (frozen && e instanceof Failure && e.status >= 500) {
          // 等待回执期间保留原请求和输入，继续复查授权。
          timer = window.setTimeout(read, 5000)
          return
        }
        handle(e)
      }
    }
    void read()
    return () => {
      controller.abort()
      clearTimeout(timer)
    }
  }, [ctx.signal, selected, version, compare, batch, refresh, busy, frozen])

  const save: Save = async (path, body, revision) => {
    if (ctx.signal.aborted || loading.current) return
    loading.current = true
    setBusy(true)
    setMessage('')
    const signature = JSON.stringify([path, body, revision])
    if (intent.current?.signature !== signature)
      intent.current = { signature, key: crypto.randomUUID() }
    try {
      const receipt = await write<{ runs?: { id: string; item_id: string }[] }>(
        ctx,
        root + path,
        body,
        revision,
        intent.current.key,
      )
      if (ctx.signal.aborted) return
      intent.current = null
      setPlan(undefined)
      if (path === '/batches') {
        setMarked([])
        if (receipt.runs?.length) choose(receipt.runs[0].item_id)
        setMessage('已提交，离开本页后仍可在材料库查看进度。')
      } else {
        if (path.endsWith('/reparse')) choose(selected)
        setMessage('已保存，请核对最新状态。')
      }
    } catch (e) {
      if (ctx.signal.aborted) return
      if (e instanceof Failure && [400, 409, 422].includes(e.status)) {
        setPlan(undefined)
        setMessage(e.message)
      } else handle(e)
    } finally {
      loading.current = false
      setBusy(false)
    }
  }
  return {
    snapshot,
    freeze,
    busy,
    error,
    message,
    selected,
    version,
    batch,
    setBatch,
    marked,
    setMarked,
    compare,
    targetUnit,
    setCompare,
    plan,
    setPlan,
    choose,
    reload,
    save,
  }
}
