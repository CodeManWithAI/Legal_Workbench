import { useEffect, useRef, useState } from 'react'
import { api, Failure } from './api'
import { type Context, showDate } from './case-api'
import { Badge, Button, Notice, Section } from './ui'

type Action = 'resume' | 'cancel'
type Run = {
  run_id: string
  created_at: string
  revision: number
  total: number
  completed: number
  failed: number
  state: string
  reason: string | null
  synthetic: boolean
  can_view_cost: boolean
  actions: Action[]
}
type Cost = { settled: string; reserved: string; pending: string }
const stages: Record<string, string> = {
  PENDING: '已提交',
  QUEUED: '排队中',
  RUNNING: '处理中',
  RETRYING: '正在重试',
  WAITING: '等待前序任务',
  BLOCKED: '已暂停',
  PARTIAL_SUCCESS: '部分完成',
  FAILED: '未完成',
  SUCCEEDED: '已完成',
  CANCELLED: '已取消',
}

function guidance(run: Run) {
  switch (run.state) {
    case 'SUCCEEDED':
      return '全部项目已处理。'
    case 'CANCELLED':
      return '任务已取消，未完成的项目不再处理。'
    case 'FAILED':
    case 'PARTIAL_SUCCESS':
      return '未完成的项目需要核对。请将查询编号提供给运维人员。'
    case 'PENDING':
    case 'QUEUED':
      return '正在排队，轮到时会自动开始。可以继续办理其他事项。'
    case 'RETRYING':
      return '进度已保留，正在自动重试。请勿重复提交。'
    case 'WAITING':
      return '前序任务尚未完成。进度已保留，请稍后查看。'
    case 'RUNNING':
      return '可以离开此页，稍后返回查看进度。'
  }
  switch (run.reason) {
    case 'BUDGET':
      return '剩余额度不足，已完成的内容已保留。请联系预算负责人，补足后再继续。'
    case 'CAPACITY':
      return '正在等待可用资源，请稍后查看。'
    case 'REVOKED':
      return '原授权已失效。请先核对当前的办案权限。'
    case 'STALE':
      return '材料已变更。请核对最新版本，原任务无法继续。'
    case 'PENDING_COST':
      return '费用正在核对中。请勿重复提交。'
    case 'DEPENDENCY':
      return '前序项目尚未通过核对，后续项目暂时无法处理。请联系运维人员。'
    case 'TIMEOUT':
      return '等待时间已超过限期。请提供查询编号，核实未完成的项目。'
    case 'UNAVAILABLE':
    case 'CONFIG':
      return '服务暂时无法使用。进度已保留，请联系运维人员。'
    case 'QUALITY':
      return '有项目未通过核对，进度已保留。请提供查询编号核实原因。'
    default:
      return '进度已保留。如需帮助，请将查询编号提供给运维人员。'
  }
}

function restricted(error: unknown) {
  return error instanceof Failure && [401, 403, 404].includes(error.status)
}

// 每次只订阅当前显示的任务，避免旧任务占满浏览器的同源连接。
export function CaseTasks({ ctx, path }: { ctx: Context; path: string }) {
  const [runs, setRuns] = useState<Run[]>([])
  const [selected, select] = useState(0)
  const [switching, setSwitching] = useState(false)
  const [failed, setFailed] = useState(false)
  const base = path + '/ai-runs'
  const { signal, open } = ctx

  useEffect(() => {
    void api<{ items: Run[] }>(base, { signal })
      .then(({ items }) => {
        if (!signal.aborted) setRuns(items)
      })
      .catch((error) => {
        // 任务服务尚未启用时不影响既有案件页。
        if (!signal.aborted && error instanceof Failure && error.status === 401) open(path)
      })
  }, [base, signal, open, path])

  const current = runs[selected]
  if (!current) return null

  async function switchTo(id: string) {
    setFailed(false)
    setSwitching(true)
    try {
      // 切换前重查可见列表，避免从旧页面状态恢复已失效的任务。
      const { items } = await api<{ items: Run[] }>(base, { signal })
      if (signal.aborted) return
      setRuns(items)
      select(Math.max(0, items.findIndex((r) => r.run_id === id)))
    } catch (error) {
      if (signal.aborted) return
      if (restricted(error)) return open(path)
      setFailed(true)
    } finally {
      if (!signal.aborted) setSwitching(false)
    }
  }

  return (
    <Section
      title="任务进度"
      action={
        runs.length > 1 && (
          <select
            className="field max-w-full sm:w-auto"
            aria-label="选择任务"
            value={current.run_id}
            disabled={switching}
            onChange={(e) => void switchTo(e.target.value)}
          >
            {runs.map((run) => (
              <option key={run.run_id} value={run.run_id}>
                {showDate(run.created_at)} · {run.run_id.slice(0, 8)}
              </option>
            ))}
          </select>
        )
      }
    >
      {failed && <Notice>任务列表暂时无法更新，请稍后再试。</Notice>}
      <CurrentTask key={current.run_id} ctx={ctx} path={path} initial={current} />
    </Section>
  )
}

function CurrentTask({ ctx, path, initial }: { ctx: Context; path: string; initial: Run }) {
  const [run, setRun] = useState(initial)
  const [notice, setNotice] = useState('')
  const [offline, setOffline] = useState(false)
  const [busy, setBusy] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const [cost, setCost] = useState<Cost>()
  const [controller] = useState(() => new AbortController())
  const revision = useRef(initial.revision)
  const recheck = useRef<() => Promise<void>>(async () => {})
  const request = useRef<{ action: Action; revision: number; key: string } | null>(null)
  const { signal, open } = ctx
  const url = path + '/ai-runs/' + initial.run_id

  useEffect(() => {
    let stream: EventSource | undefined
    let timer = 0
    let generation = 0
    const scope = AbortSignal.any([signal, controller.signal])

    function close() {
      stream?.close()
      window.clearTimeout(timer)
    }
    function clear() {
      close()
      if (!scope.aborted) open(path)
    }
    function accept(next: Run) {
      if (scope.aborted || next.run_id !== initial.run_id || next.revision < revision.current) return
      if (next.revision > revision.current) {
        setConfirm(false)
        setCost(undefined)
        setNotice('')
      }
      revision.current = next.revision
      setOffline(false)
      setRun(next)
    }
    async function refresh() {
      if (scope.aborted) return
      const ticket = ++generation
      close()
      try {
        const snapshot = await api<Run>(url, { signal: scope })
        if (scope.aborted || ticket !== generation) return
        accept(snapshot)
        // 已用短查询恢复状态，稍后再重连。
        timer = window.setTimeout(connect, 2000)
      } catch (error) {
        if (scope.aborted || ticket !== generation) return
        if (restricted(error)) return clear()
        setOffline(true)
        timer = window.setTimeout(refresh, 4000)
      }
    }
    function connect() {
      if (scope.aborted) return
      if (typeof EventSource === 'undefined') return void refresh()
      const feed = new EventSource('/api/v1' + url + '/events')
      stream = feed
      feed.addEventListener('progress', (event) => {
        if (feed.readyState === EventSource.CLOSED) return
        const seq = Number(event.lastEventId)
        if (seq <= revision.current) return
        if (seq !== revision.current + 1) return void refresh()
        try {
          const next: Run = JSON.parse(event.data)
          if (seq !== next.revision || next.run_id !== initial.run_id) return void refresh()
          accept(next)
        } catch {
          void refresh()
        }
      })
      feed.addEventListener('reset', () => void refresh())
      feed.addEventListener('access-ended', clear)
      feed.onerror = () => void refresh()
    }
    recheck.current = refresh
    connect()
    scope.addEventListener('abort', close, { once: true })
    return () => {
      controller.abort()
      close()
    }
  }, [controller, initial.run_id, open, path, signal, url])

  async function act(action: Action) {
    if (busy || offline || !run.actions.includes(action)) return
    setConfirm(false)
    setBusy(true)
    setNotice('')
    if (request.current?.action !== action || request.current.revision !== run.revision) {
      request.current = { action, revision: run.revision, key: crypto.randomUUID() }
    }
    const scope = AbortSignal.any([signal, controller.signal])
    try {
      await api(url + '/' + action, {
        body: {},
        token: ctx.user.csrf_token,
        signal: scope,
        revision: run.revision,
        key: request.current.key,
        active: true,
      })
      request.current = null
    } catch (error) {
      if (scope.aborted) return
      if (restricted(error)) return open(path)
      const failed = error as Failure
      if (revision.current === run.revision) {
        setNotice(failed.status === 503 ? '尚未确认操作结果，请核对进度后再试。' : failed.message)
      }
    }
    await recheck.current()
    if (!scope.aborted) setBusy(false)
  }

  async function toggleCost() {
    if (cost) return setCost(undefined)
    const scope = AbortSignal.any([signal, controller.signal])
    setNotice('')
    try {
      const amount = await api<Cost>(path + '/ai-usage', { signal: scope })
      if (!scope.aborted && revision.current === run.revision) setCost(amount)
    } catch (error) {
      if (scope.aborted) return
      if (restricted(error)) return open(path)
      setNotice('费用暂时无法读取，请稍后查看。')
    }
  }

  const left = run.total - run.completed
  const tone = run.state === 'SUCCEEDED' ? 'green'
    : run.state === 'FAILED' ? 'red'
      : run.state === 'BLOCKED' || run.state === 'PARTIAL_SUCCESS' ? 'amber' : 'neutral'
  return (
    <div className="grid min-w-0 gap-3 border-t border-line pt-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone={tone}>{stages[run.state] ?? '待核对'}</Badge>
          <p role="status" className="font-medium">
            已完成 {run.completed} / {run.total} 项
            {left > 0 && '，还有 ' + left + ' 项未完成'}
            {run.failed > 0 && '（其中 ' + run.failed + ' 项失败）'}
          </p>
        </div>
        {run.synthetic && <span className="text-xs text-muted">测试任务 · 仅使用虚构样本</span>}
      </div>
      <progress
        aria-label="已完成项目"
        className="h-2 w-full overflow-hidden rounded-full accent-teal"
        value={run.completed}
        max={run.total}
      />
      <p>{guidance(run)}</p>
      {offline && <Notice>连接暂时中断，以上为上次进度。恢复后会自动更新。</Notice>}
      {notice && <div role="alert"><Notice>{notice}</Notice></div>}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-xs leading-5 text-muted">
          <p>提交于 {showDate(run.created_at)}</p>
          <p className="break-all select-all">查询编号 {run.run_id}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {run.can_view_cost && <Button onClick={toggleCost}>{cost ? '收起费用' : '查看费用'}</Button>}
          {run.actions.includes('cancel') && !confirm && (
            <Button disabled={busy || offline} onClick={() => setConfirm(true)}>取消任务</Button>
          )}
          {run.actions.includes('resume') && !confirm && (
            <Button tone="primary" disabled={busy || offline} onClick={() => void act('resume')}>
              继续处理
            </Button>
          )}
        </div>
      </div>
      {confirm && run.actions.includes('cancel') && (
        <div role="alert" className="flex flex-wrap items-center gap-3 rounded-lg bg-paper p-3">
          <p className="mr-auto">取消后不能恢复，已产生的费用仍需核对。</p>
          <Button onClick={() => setConfirm(false)}>返回</Button>
          <Button tone="danger" disabled={busy || offline} onClick={() => void act('cancel')}>
            确认取消任务
          </Button>
        </div>
      )}
      {cost && run.can_view_cost && (
        <div className="rounded-lg bg-paper p-4">
          <p className="font-medium">本案当前任期内的任务费用</p>
          <div className="mt-2 flex flex-wrap gap-x-6 gap-y-2 tabular-nums">
            <span>已结算 ¥{cost.settled}</span>
            <span>已预留 ¥{cost.reserved}</span>
            <span>其中待核对 ¥{cost.pending}</span>
          </div>
        </div>
      )}
    </div>
  )
}
