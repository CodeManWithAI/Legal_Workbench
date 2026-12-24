import { useEffect, useRef, useState } from 'react'
import { api, Failure } from './api'
import { write } from './intake-api'
import type { EvidenceProps } from './EvidenceSources'
import type { Board } from './useReasoning'

type Draft = {
  id: string; plan_id: string; issue: string; row_ids: string[]; side: string
  opponent: string; text: string; created_at: string; stale: boolean
}
type Summary = { mode: 'standard' | 'limited'; parent_run_id: string | null; id: string; issue: string; revision: number; state: string; stale: boolean; row_ids: string[]; created_at: string; side: string; opponent: string }
export type Options = Board & {
  route_id: string | null; standard: boolean; limited: boolean; blockers: string[]; drafts: Draft[]; runs: Summary[]
}
export type Anchor = {
  alias: string; kind: 'element' | 'fact' | 'evidence' | 'law'
  id: string; text: string; version: string
}
export type Difference = {
  element: string; refs: [string, string]; difference_yuan: string; status: 'pending_verification'
}
type SourceChange = { before: string | null; after: string | null; change: string }
type ComparedRisk = { key: string; risk: string; gap: string; impact: string }
export type Plan = {
  changes: SourceChange[] | null
  mode: 'standard' | 'limited'
  differences: Difference[]
  plan_id: string; digest: string; expires_at: string; quote: string
  can_start: boolean; can_draft: boolean; blockers: string[]; uncovered: string[]; sources: Anchor[]
  steps: { model: string; version: string; location: string; phase: string; input_limit: number; output_limit: number; timeout: number }[]
}
export type Part = {
  round: number
  id: string; key: string; revision: number; author: string; kind: string; target?: string
  text: string; refs: string[]; burden?: string; alternative?: string; condition?: string; gap?: string
  impact?: string; risk?: string; choice?: string
}
export type Check = {
  id: string | null; dimension: string; status: 'pass' | 'issue' | 'insufficient' | 'not_run'
  text: string; reason: string; impact: string; repair: string; parts: string[]; refs: string[]; route: string
}
export type Issue = {
  id: string; check_id: string; revision: number; reason: string; scope: string; severity: string
  state: string; refs: string[]; parts: string[]; route: string; repair: string
}
export type Report = Summary & {
  strategy_available?: boolean
  practice?: import('./Hearing').Practice
  comparison?: { hidden: boolean; sources: SourceChange[]; rows: {
    element: string; before?: string; after?: string; prior_risks: ComparedRisk[]; risks: ComparedRisk[]; remaining: string
  }[] }
  round: number
  directions: { name: string; status: string; questions: string[]; remaining: string[] }[]
  differences: Difference[]
  stop_reason: string | null; parts: Part[]; preread: Part[]; history: Part[]
  actual_statements: {alias: string; speaker: string; quote: string; confirmed: boolean}[]
  steps: { phase: string; skill: string; round: number; state: string }[]
  checks: Check[]; issues: Issue[]; review_current: boolean; review_set: string | null; content_digest: string | null
  can_approve: boolean; can_reserve: boolean; blockers: string[]; can_decide: boolean; can_revise: boolean
  decision: { choice: string; scope: string; reason: string; residual_risks: string[]; strategy_effect: string } | null
  transfers: { issue_id: string; id: string; kind: string; target_id: string; task_id?: string; task_state?: string }[]
  targets: { kind: string; target_id: string; target_revision: number; label: string }[]
  people: { owner_id: string; display_name: string; can_receive: boolean }[]; matrix_version: string | null
  costs: { cap: string; reserved: string; pending: string; settled: string; usage: Record<string, number> }
  sources: Anchor[]; actions: string[]; uncovered: string[]
}
type View = { options: Options; report?: Report }
type Action = { path: string; body: object; revision?: number }
type Receipt = { id: string }
type Request = {
  read: (run?: string) => void
  post: <T>(action: Action, done: (receipt: T) => void) => void
}

export function useArguments({ base, ctx, lost }: EvidenceProps) {
  const path = base + '/organization/arguments'
  const [view, display] = useState<View>()
  const [busy, pending] = useState(false)
  const [error, fail] = useState('')
  const [notice, notify] = useState('')
  const [plan, preview] = useState<Plan>()
  const request = useRef<Request | null>(null)
  useEffect(() => {
    const controller = new AbortController()
    const signal = AbortSignal.any([controller.signal, ctx.signal])
    const keys = new Map<string, string>()
    let seq = 0
    let saving = false
    let timer: number
    let last = ''
    let opened = ''
    let connectionLost = false
    // 仅记同一浏览历史项中的运行编号。切换标签清屏后，先由接口重新核权再展示。
    const remembered = history.state?.argumentRun
    const initial = typeof remembered === 'string' && /^[0-9a-f-]{36}$/.test(remembered) ? remembered : ''
    const denied = (e: unknown) => e instanceof Failure && [401, 403, 404].includes(e.status)
    const poll = (delay = 15000) => {
      clearTimeout(timer)
      timer = window.setTimeout(() => read(opened, true), delay)
    }
    // 每次从隐藏状态恢复都要重新核权。前次轮询不得覆盖新页面或写入结果。
    async function read(run = '', background = false) {
      if (signal.aborted || saving) return
      clearTimeout(timer)
      const ticket = ++seq
      if (!background) pending(true)
      try {
        const options = await api<Options>(path + '/options', { signal })
        if (signal.aborted || ticket !== seq) return
        const report = run ? await api<Report>(path + '/runs/' + run, { signal }) : undefined
        if (signal.aborted || ticket !== seq) return
        const version = JSON.stringify([options.version, options.route_id, options.standard, options.limited,
          options.rows.map(r => [r.id, r.revision, r.state])])
        if (last && version !== last) {
          preview(undefined)
          notify('要件、依据或运行配置有更新，请重新核对范围。')
        }
        last = version
        opened = run
        if (history.state?.argumentRun !== run) {
          history.replaceState({ ...history.state, argumentRun: run, argumentPage: 0 }, '')
        }
        display({ options, report })
        if (!background || connectionLost) fail('')
        connectionLost = false
        poll(report && (['QUEUED', 'RUNNING'].includes(report.state) || ['QUEUED', 'RUNNING'].includes(report.practice?.items[0]?.state ?? '')) ? 3000 : 15000)
      } catch (e) {
        if (signal.aborted || ticket !== seq) return
        if (denied(e)) {
          history.replaceState(null, '')
          return lost()
        }
        if (background && opened && (!(e instanceof Failure) || e.status >= 500)) {
          connectionLost = true
          fail('连接中断，请恢复后刷新。提交时将重新核对主办权限和版本。')
          poll(5000)
          return
        }
        display(undefined)
        preview(undefined)
        fail('暂时无法读取论证工作台，请核对连接后重试。')
      } finally {
        if (!signal.aborted && ticket === seq) pending(false)
      }
    }
    async function post<T>(action: Action, done: (receipt: T) => void) {
      if (signal.aborted || saving) return
      saving = true
      ++seq
      clearTimeout(timer)
      pending(true)
      notify('')
      fail('')
      const signature = JSON.stringify(action)
      const key = keys.get(signature) ?? crypto.randomUUID()
      keys.set(signature, key)
      try {
        const result = await write<T>({ ...ctx, signal }, path + action.path, action.body, action.revision, key)
        if (signal.aborted) return
        keys.delete(signature)
        saving = false
        pending(false)
        poll()
        done(result)
      } catch (e) {
        if (signal.aborted) return
        saving = false
        pending(false)
        if (denied(e)) return lost()
        if (e instanceof Failure && [409, 412].includes(e.status)) {
          preview(undefined)
          notify(e.message + ' 请核对当前版本。')
          void read(opened)
        } else {
          fail(e instanceof Failure && e.status < 500 ? e.message : '暂未收到回执，请核对后重试。相同请求沿用原编号。')
          poll()
        }
      }
    }
    function check() {
      if (!document.hidden) void read(opened, true)
    }
    request.current = { read, post }
    document.addEventListener('visibilitychange', check)
    void read(initial)
    return () => {
      request.current = null
      controller.abort()
      clearTimeout(timer)
      document.removeEventListener('visibilitychange', check)
    }
  }, [ctx.signal, path])

  const read = (id?: string) => request.current?.read(id)
  const preflight = (body: object) => request.current?.post<Plan>({ path: '/plans', body }, preview)
  function draft(text: string) {
    if (!plan?.can_draft) return
    const { plan_id, digest } = plan
    request.current?.post<Receipt>({ path: '/drafts', body: { plan_id, digest, text } }, () => {
      preview(undefined)
      notify('已保存人工草稿，可在历史记录中查看。')
      read()
    })
  }
  function start() {
    if (!plan?.can_start) return
    const { plan_id, digest } = plan
    request.current?.post<Receipt>({ path: '/runs', body: { plan_id, digest, confirmed: true } }, ({ id }) => {
      preview(undefined)
      read(id)
    })
  }
  function control(action: string, reason: string) {
    if (!view?.report) return
    const { id, revision } = view.report
    request.current?.post<Receipt>({ path: '/runs/' + id + '/control', revision, body: { action, reason } }, () => read(id))
  }
  function save(path: string, body: object, message: string) {
    if (!view?.report) return
    const { id, revision } = view.report
    request.current?.post<Receipt>({ path: '/runs/' + id + '/' + path, revision, body }, () => {
      notify(message)
      read(id)
    })
  }
  function reset() {
    preview(undefined)
    notify('')
    fail('')
  }
  return { view, plan, error, notice, busy, read, preflight, draft, start, control, save, reset }
}
export type Actions = ReturnType<typeof useArguments>
