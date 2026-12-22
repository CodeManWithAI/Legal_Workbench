import { useState, useEffect, useRef } from 'react'
import { api, Failure } from './api'
import { showDate } from './case-api'
import { Button, Section, Empty, Notice, Badge } from './ui'
import { Receipt } from './Receipt'
import { Draft } from './Draft'
import {
  write,
  size,
  type Props,
  type Settings,
  type Page,
  type Prior,
  type Batch,
} from './intake-api'
import { transmit } from './transmit'
import { type Options, runStates } from './parsing'

const states: Record<string, string> = {
  uploading: '待提交',
  submitted: '已提交',
  paused: '已暂停',
  isolated: '已隔离',
  UPLOADING: '待传输',
  MERGED: '校验通过，待提交',
  SECURITY_CHECK: '待安全检查',
  FAILED: '检查失败',
  QUARANTINED: '风险隔离',
  ACCEPTED: '已接收',
  BLOCKED: '已封锁',
  ISOLATED: '已隔离',
}

export function Intake({ ctx, item }: Props) {
  const [opts, setOpts] = useState<Settings>()
  const [page, setPage] = useState<Page>()
  const [draft, setDraft] = useState(false)
  const [prior, setPrior] = useState<Prior>()
  const [current, setCurrent] = useState<Batch>()
  const [progress, setProgress] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [cursor, setCursor] = useState('')
  const [processing, setProcessing] = useState<Record<string, string>>({})
  const keys = useRef(new Map<string, string>())
  const base = '/cases/' + item.id
  const list = base + '/submissions'
  const { signal } = ctx
  const path = list + '/' + current?.id
  useEffect(() => {
    setProcessing({})
    if (
      !current ||
      !opts?.parsing_enabled ||
      !opts.manager ||
      draft ||
      busy ||
      !current.items.some((i) => i.source_check === 'CHECKED')
    )
      return
    const c = new AbortController()
    const scope = AbortSignal.any([signal, c.signal])
    let timer: number
    async function status() {
      try {
        const options = await api<Options>(base + '/parsing/options', { signal: scope })
        if (scope.aborted) return
        const result: Record<string, string> = {}
        for (const i of options.items) {
          if (i.runs[0] && !i.can_start)
            result[i.item_id] = runStates[i.runs[0].status] || '状态待核'
        }
        setProcessing(result)
        timer = window.setTimeout(status, 10000)
      } catch (e) {
        if (scope.aborted) return
        setProcessing({})
        if (e instanceof Failure && [401, 403, 404].includes(e.status)) fail(e)
      }
    }
    void status()
    return () => {
      c.abort()
      clearTimeout(timer)
    }
  }, [current, opts, signal, busy, draft])
  function fail(e: unknown) {
    if (signal.aborted) return
    const f = e as Failure
    if (f.status === 401) return ctx.open('/cases')
    if (f.status === 404) return ctx.open(base)
    if (f.status === 412 && current) {
      setError('条目已更新，请重新打开批次确认。')
      setCurrent(undefined)
      return
    }
    if (f.status === 403) {
      setPage(undefined)
      setOpts(undefined)
      setDraft(false)
      setCurrent(undefined)
      setPrior(undefined)
      setError('暂无收件权限，请联系本案主办律师。')
      return
    }
    setError(f.message + (f.rid ? ' · 请求号 ' + f.rid : ''))
  }
  async function refresh(next = '', id?: string) {
    const config = await api<Settings>(base + '/intake-options', { signal })
    const rows = await api<Page>(list + '?cursor=' + encodeURIComponent(next), { signal })
    const selected = id ? await api<Batch>(list + '/' + id, { signal }) : undefined
    if (!signal.aborted) {
      setOpts(config)
      setPage(rows)
      setCursor(next)
      setCurrent(selected)
    }
  }
  async function act(fn: () => Promise<unknown>) {
    if (busy || signal.aborted) return
    setError('')
    setBusy(true)
    try {
      await fn()
    } catch (e) {
      fail(e)
    } finally {
      setBusy(false)
      setProgress('')
    }
  }
  useEffect(() => {
    void refresh('', new URLSearchParams(location.search).get('batch') || undefined).catch(fail)
  }, [])
  // 文件选择器返回时保留未提交表单，同时复核本人身份和当前授权。
  useEffect(() => {
    if (!opts || (!draft && current?.state !== 'uploading')) return
    const reopen = () => {
      void api<Settings>(base + '/intake-options', { signal })
        .then((next) => {
          if (signal.aborted) return
          if (
            next.viewer !== opts.viewer ||
            next.manager !== opts.manager ||
            JSON.stringify(next.grants) !== JSON.stringify(opts.grants)
          ) {
            ctx.open(base + '?tab=证据收件')
          }
        })
        .catch(fail)
    }
    window.addEventListener('focus', reopen)
    return () => window.removeEventListener('focus', reopen)
  }, [opts, draft, current])
  useEffect(() => {
    if (busy || !current?.items.some((i) => i.state === 'SECURITY_CHECK')) return
    const abort = new AbortController()
    const id = setTimeout(() => {
      void api<Batch>(path, { signal: AbortSignal.any([signal, abort.signal]) })
        .then((r) => {
          if (!signal.aborted && !abort.signal.aborted) setCurrent(r)
        })
        .catch((e) => {
          if (!abort.signal.aborted) fail(e)
        })
    }, 3000)
    return () => {
      abort.abort()
      clearTimeout(id)
    }
  }, [current, busy])
  async function send(batch: Batch, files: { file: File; item_key: string }[]) {
    try {
      await transmit(ctx, list + '/' + batch.id, batch, files, setProgress)
    } finally {
      if (!signal.aborted) await refresh('', batch.id)
    }
  }
  async function submit(b: Batch) {
    const key = keys.current.get(b.id) ?? crypto.randomUUID()
    keys.current.set(b.id, key)
    try {
      await write(ctx, path + '/submit', {}, b.revision, key)
    } catch (e) {
      if ((e as Failure).status !== 503) throw e
      const stored = await api<Batch>(path, { signal })
      if (stored.state !== 'submitted') throw e
    }
    await refresh('', b.id)
  }
  const upload = opts?.actions.includes('upload')
  const tasksOnly =
    !draft && !current && new URLSearchParams(location.search).get('tasks') === 'open'
  return (
    <>
      <div className="flex items-center justify-between gap-2">
        <div className="flex flex-wrap items-baseline gap-3 min-w-0">
          <h1 className="font-bold">{tasksOnly ? '补证与核查任务' : '证据收件'}</h1>
          <span className="text-sm text-muted break-all">
            代理方 {item.represented_party || '待确认'}
          </span>
        </div>
        {tasksOnly && <Button onClick={() => ctx.open(base + '?tab=证据收件')}>前往收件</Button>}
      </div>
      {tasksOnly && opts && !opts.manager && !opts.tasks.length && <Notice>暂无可见任务。</Notice>}
      {error && (
        <div role="alert" className="grid gap-2">
          <Notice tone="red">{error}</Notice>
          {!draft && (
            <div>
              <Button disabled={busy} onClick={() => void act(() => refresh('', current?.id))}>
                重新查询收件
              </Button>
            </div>
          )}
        </div>
      )}
      {progress && (
        <p role="status" className="break-all text-teal">
          {progress}
        </p>
      )}
      {opts && page && (
        <>
          {!draft && !current && (opts.manager || opts.tasks.length > 0) && (
            <details open={tasksOnly} className="rounded-xl bg-white border border-line p-4">
              <summary className="font-bold">补证与核查任务 · {opts.tasks.length}</summary>
              {opts.manager && (
                <form
                  className="grid sm:grid-cols-[1fr_1fr_auto] gap-2 mt-4"
                  onSubmit={(e) => {
                    e.preventDefault()
                    const form = e.currentTarget
                    const data = new FormData(form)
                    void act(async () => {
                      await write(ctx, base + '/intake-tasks', Object.fromEntries(data.entries()))
                      form.reset()
                      await refresh()
                    })
                  }}
                >
                  <input
                    required
                    className="field"
                    name="title"
                    aria-label="补证说明"
                    placeholder="补证说明"
                    maxLength={300}
                  />
                  <select
                    name="owner_id"
                    aria-label="任务负责人"
                    className="field"
                    required
                    defaultValue=""
                  >
                    <option disabled value="">
                      任务负责人
                    </option>
                    {opts.people.map((p) => (
                      <option key={p.owner_id} value={p.owner_id}>
                        {p.display_name}
                      </option>
                    ))}
                  </select>
                  <Button disabled={busy} type="submit">
                    派发补证
                  </Button>
                </form>
              )}
              {opts.tasks.map((t) => (
                <div className="mt-3 break-all" key={t.id}>
                  <span>
                    {t.title} · {t.state === 'open' ? '待处理' : '待核验'}
                  </span>
                  　{opts.people.find((p) => p.owner_id === t.owner_id)?.display_name}
                  <p className="text-xs text-muted">
                    任务 ID {t.id} {t.related_id && ' · 条目 ' + t.related_id}
                  </p>
                </div>
              ))}
            </details>
          )}
          {draft && (
            <Draft
              opts={opts}
              prior={prior}
              busy={busy}
              close={() => setDraft(false)}
              start={(key, payload, entries) =>
                act(async () => {
                  const created = await write<{ id: string }>(ctx, list, payload, undefined, key)
                  const batch = await api<Batch>(list + '/' + created.id, { signal })
                  setDraft(false)
                  setCurrent(batch)
                  await send(batch, entries)
                })
              }
            />
          )}
          {!tasksOnly && !draft && !current && opts.grants.upload?.kind === 'item' && (
            <Section title="指定条目补正">
              {opts.grants.upload.ids.map((id) => (
                <div className="flex flex-wrap gap-2 items-center break-all mb-2" key={id}>
                  条目 {id}
                  <Button
                    onClick={() => {
                      setPrior({ id, batch: '', name: id })
                      setDraft(true)
                    }}
                  >
                    补交更正
                  </Button>
                </div>
              ))}
            </Section>
          )}
          {!tasksOnly && !draft && !current && (
            <Section
              title={opts.manager ? '本案收件' : '可见收件'}
              action={
                upload &&
                opts.grants.upload?.kind !== 'item' && (
                  <Button
                    tone="primary"
                    disabled={busy}
                    onClick={() => {
                      setPrior(undefined)
                      setDraft(true)
                      setError('')
                    }}
                  >
                    新建收件单
                  </Button>
                )
              }
            >
              {!page.items.length ? (
                <Empty>暂无收件记录</Empty>
              ) : (
                page.items.map((b) => (
                  <button
                    key={b.id}
                    disabled={busy}
                    className="flex w-full flex-wrap items-center gap-3 border-t border-line py-4 text-left hover:bg-paper"
                    onClick={() => void act(() => refresh(cursor, b.id))}
                  >
                    <strong className="text-teal">{b.submission_no}</strong>
                    <Badge>{states[b.state]}</Badge>
                    <span className="ml-auto text-muted">{showDate(b.created_at)} ›</span>
                  </button>
                ))
              )}
              <div className="mt-2 flex gap-2">
                {cursor && <Button onClick={() => void act(() => refresh())}>回到首页</Button>}
                {page.next_cursor && (
                  <Button onClick={() => void act(() => refresh(page.next_cursor!))}>下一页</Button>
                )}
              </div>
            </Section>
          )}
          {current && !draft && (
            <Section
              title={current.submission_no + ' · ' + states[current.state]}
              sub={
                (current.uploader_name ? '上传人 ' + current.uploader_name + '　' : '') +
                (current.submitted_at
                  ? '提交于 ' + showDate(current.submitted_at)
                  : '建批于 ' + showDate(current.created_at))
              }
              action={
                <Button disabled={busy} onClick={() => void act(() => refresh(cursor))}>
                  返回收件列表
                </Button>
              }
            >
              {current.items.map((i) => (
                <article
                  key={i.id + i.revision}
                  className="border-t border-line py-4 grid min-w-0 gap-3"
                >
                  <div className="flex flex-wrap gap-2 items-center">
                    <strong className="break-all">{i.original_name}</strong>
                    {size(i.size_bytes)}
                    <Badge>{i.sensitivity}</Badge>
                    <Badge
                      tone={
                        i.state === 'ACCEPTED'
                          ? 'green'
                          : i.state === 'SECURITY_CHECK'
                            ? 'amber'
                            : 'neutral'
                      }
                    >
                      {states[i.state]}
                    </Badge>
                  </div>
                  {i.receipt_no && <p className="text-muted">回执号 {i.receipt_no}</p>}
                  {i.failure_code && (
                    <Notice>
                      检查提示 {i.failure_code} ·{' '}
                      {i.state === 'SECURITY_CHECK' ? '服务恢复后自动重试' : '请核对文件并另行补交'}
                    </Notice>
                  )}
                  {current.mine && current.state === 'uploading' && i.state === 'UPLOADING' && (
                    <label>
                      重选原文件续传{' '}
                      <input
                        type="file"
                        disabled={busy}
                        className="max-w-full"
                        onChange={(e) => {
                          const file = e.target.files?.[0]
                          e.target.value = ''
                          if (file) void act(() => send(current, [{ file, item_key: i.item_key }]))
                        }}
                      />
                    </label>
                  )}
                  <Receipt
                    i={i}
                    ctx={ctx}
                    url={path + '/items/' + i.id}
                    busy={busy}
                    manager={opts.manager}
                    parsing={!!opts.parsing_enabled && !!ctx.options.evidence_organization}
                    parseState={processing[i.id]}
                    act={act}
                    refresh={() => refresh(cursor, current.id)}
                    correct={
                      upload &&
                      i.receipt_no &&
                      (opts.grants.upload?.kind !== 'item' || opts.grants.upload.ids.includes(i.id))
                        ? () => {
                            setPrior({ id: i.id, batch: current.id, name: i.original_name })
                            setDraft(true)
                          }
                        : undefined
                    }
                  />
                </article>
              ))}
              {current.state === 'uploading' && current.mine && (
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p>请核对案件和全部 {current.items.length} 件材料，提交后进入安全检查。</p>
                  <Button
                    tone="primary"
                    disabled={busy || current.items.some((i) => i.state !== 'MERGED')}
                    onClick={() => void act(() => submit(current))}
                  >
                    确认提交
                  </Button>
                </div>
              )}
            </Section>
          )}
        </>
      )}
    </>
  )
}
