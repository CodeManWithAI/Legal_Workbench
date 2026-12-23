import { useEffect, useRef, useState } from 'react'
import { api, Failure } from './api'
import type { Context } from './case-api'
import { Badge, Button, Notice, Section } from './ui'

type Source = { title: string; location: string; text: string; version: string }
type Branch = {
  unit_id: string
  phase: string
  skill: string
  quality: string
  state: string
  started_at: string | null
  finished_at: string | null
  reason: string | null
  ready_at: string
  queued_at: string | null
  active_attempt_no: number
  finding: { text: string; refs: Source[] } | null
  review: { decision: string; reason: string; at: string } | null
}
type Run = {
  id: string
  revision: number
  state: string
  phase: string
  reason: string | null
  created_at: string
  expires_at: string
  branches: Branch[]
  budget: { pending: number; held: number; used: number; limit: number }
  targets: { key: string; question: string }[]
  summary: string
  batch: string | null
  decision: string | null
}
type View = {
  signature: string
  plan: { scope: string; estimate: number; limit: number; timeout: number }
  labels: Record<string, string>
  sources: Record<string, Source>
  history: { id: string; created_at: string }[]
  run: Run | null
}

const labels: Record<string, string> = {
  PENDING: '等待受理',
  QUEUED: '等待资源',
  RUNNING: '执行中',
  CLAIMED: '已领取',
  RETRYING: '恢复中',
  FAILED: '执行失败',
  CANCELLED: '已取消',
  WAITING: '等待汇总',
  BLOCKED: '受阻',
  SUCCEEDED: '执行完成',
  PARTIAL_SUCCESS: '部分完成',
  INITIAL: '六路初查',
  FOLLOWUP: '专项核查',
  DECIDED: '决定已保存',
  APPROVAL: '等待主办确认',
  EMPTY: '已查无命中',
  MISSING: '必要输入缺失',
  REVIEW: '复核发现',
  PASSED: '校验通过',
  UNCOVERED: '未覆盖',
  REJECTED: '校验未通过',
  accept: '已采纳',
  reject: '已驳回',
  return: '已退回',
  BUDGET: '剩余模拟额度不足，已暂停派发。额度恢复后请重新核对，不会重复执行初查。',
  CONFIG: '请核对演练服务版本',
  STALE: '材料或计划版本已变更',
  REVOKED: '原授权已失效',
  TIMEOUT: '超出核查时限',
  QUALITY: '部分发现未通过',
  UNAVAILABLE: '演练服务暂不可用',
  PENDING_COST: '用量待核，已保留预占，请勿重复执行',
  CAPACITY: '等待可用执行槽',
  DEPENDENCY: '等待前置条件',
  LIMIT: '执行次数已达上限',
  EXPIRED: '演练授权已到期',
}
const stamp = (at: string | null) =>
  at ? new Date(at).toLocaleString('zh-CN', { hour12: false }) : '—'
const final = (run: Run) =>
  ['SUCCEEDED', 'FAILED', 'PARTIAL_SUCCESS', 'CANCELLED'].includes(run.state)
type Send = (url: string, body: object, rev?: number) => Promise<void>

function Evidence({ source }: { source: Source }) {
  return (
    <blockquote className="border-l-2 border-[#42736c] bg-white px-3 py-2">
      <div className="text-xs text-muted">
        {source.title} · {source.location} · 版本 {source.version.slice(0, 8)}
      </div>
      <p className="mt-1">{source.text}</p>
    </blockquote>
  )
}

function Result({
  row,
  title,
  run,
  send,
  busy,
  base,
}: {
  row: Branch
  title: string
  run: Run
  send: Send
  busy: boolean
  base: string
}) {
  const [reason, setReason] = useState(row.review?.reason ?? '已核对原文')
  const review = (decision: string) =>
    send(base + '/' + run.id + '/review', { decision, unit_id: row.unit_id, reason }, run.revision)
  const passed = row.quality === 'PASSED'
  const fallback =
    row.quality === 'EMPTY'
      ? '已完成指定范围核查，范围内无命中。'
      : row.quality === 'MISSING'
        ? '缺少必要输入，未核查。'
        : row.quality === 'REJECTED'
          ? '引用核验失败，已隔离。'
          : labels[row.reason || ''] ||
            (row.quality === 'UNCOVERED' || final(run)
              ? '未核查，请查看执行记录。'
              : '暂无核验结果。')
  return (
    <article className="min-w-0 rounded-xl border border-[#d6e1da] bg-[#f8faf8] p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="font-semibold">
          <span className="mr-2 text-xs text-muted">{row.skill}</span>
          {title}
        </h4>
        <Badge tone={passed ? 'green' : row.quality === 'PENDING' ? 'neutral' : 'amber'}>
          {row.quality === 'PENDING'
            ? (final(run) ? '未覆盖' : labels[row.state]) || '等待执行'
            : labels[row.quality]}
        </Badge>
      </div>
      <p className="my-3 text-sm leading-6">
        {passed && row.finding ? row.finding.text : fallback}
      </p>
      <details className="text-sm">
        <summary className="cursor-pointer text-[#16685d]">
          {row.finding ? '查看原文与执行记录' : '查看执行记录'}
        </summary>
        <div className="mt-3 grid gap-2">
          {passed && row.finding?.refs.map((s) => <Evidence key={s.version} source={s} />)}
          <p className="text-xs leading-6 text-muted">
            执行状态 · {labels[row.state] || '等待执行'}
            <br />
            就绪 {stamp(row.ready_at)} · 入队 {stamp(row.queued_at)}
            <br />
            开始 {stamp(row.started_at)} · 结束 {stamp(row.finished_at)} · 尝试{' '}
            {row.active_attempt_no} 次
          </p>
        </div>
      </details>
      {passed && run.phase === 'REVIEW' && (
        <div className="mt-3 border-t border-[#d6e1da] pt-3">
          {row.review ? (
            <p className="mb-2 text-sm">
              {labels[row.review.decision]} · {row.review.reason} · {stamp(row.review.at)}
            </p>
          ) : (
            <p className="mb-2 text-sm text-muted">待律师复核</p>
          )}
          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label={title + '复核理由'}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              className="rounded border bg-white p-2 text-sm"
            >
              {['已核对原文', '依据不足', '需要补证', '存在其他解释'].map((s) => (
                <option key={s}>{s}</option>
              ))}
            </select>
            {(
              [
                ['accept', '采纳'],
                ['reject', '驳回'],
                ['return', '退回'],
              ] as const
            ).map(([action, name]) => (
              <Button key={action} disabled={busy} onClick={() => void review(action)}>
                {name}
              </Button>
            ))}
          </div>
        </div>
      )}
    </article>
  )
}

type Command = { url: string; body: object; rev?: number; key: string }

function useRun(ctx: Context, path: string, lab: boolean) {
  const base = path + '/agent-runs'
  const [view, setView] = useState<View | null>(null)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [connection, setConnection] = useState('正在核对演练权限…')
  const [busy, setBusy] = useState(false)
  const [retry, setRetry] = useState<Command | null>(null)
  const owner = useRef<{
    refresh: (id?: string) => Promise<void>
    send: (command: Command) => Promise<void>
  } | null>(null)
  useEffect(() => {
    const local = new AbortController()
    const signal = AbortSignal.any([ctx.signal, local.signal])
    let epoch = 0,
      sending = false,
      selected = '',
      revision = 0,
      timer = 0
    let stream: EventSource | undefined
    const active = () => !signal.aborted
    function close() {
      stream?.close()
      stream = undefined
      window.clearTimeout(timer)
    }
    signal.addEventListener('abort', close, { once: true })
    function denied() {
      if (!active()) return
      local.abort()
      owner.current = null
      setView(null)
      setRetry(null)
      setMessage('')
      setBusy(false)
      setError('访问资格已变化，已清除本案演练内容。')
      setConnection('已停止订阅')
    }
    function restricted(e: unknown) {
      return e instanceof Failure && [401, 403, 404].includes(e.status)
    }
    function offline() {
      if (!active()) return
      close()
      epoch++
      setView(null)
      setConnection('连接中断')
      setError('暂时无法读取运行记录。恢复连接后将按原编号自动回查，不会重新提交任务。')
      if (navigator.onLine) timer = window.setTimeout(() => void refresh(), 4000)
    }
    function connect() {
      if (!active() || stream) return
      if (!selected || typeof EventSource === 'undefined') {
        setConnection(selected ? '定时回查进度' : '已核对演练权限')
        timer = window.setTimeout(() => void refresh(), 6000)
        return
      }
      const id = selected
      const feed = new EventSource((lab ? '/agent-lab' : '') + '/api/v1' + path + '/ai-runs/' + id + '/events')
      stream = feed
      const current = () => active() && stream === feed && id === selected
      feed.onopen = () => {
        if (current()) setConnection('进度已连接')
      }
      feed.addEventListener('progress', (event) => {
        if (!current()) return
        // 进度帧只作提醒，展示的原文、额度和决定必须来自同一份获权快照。
        try {
          const data = JSON.parse(event.data)
          if (data.run_id !== id) return
          if (Number.isSafeInteger(data.revision) && data.revision <= revision) return
        } catch {
          /* 无法解析时重新读取 */
        }
        void refresh()
      })
      feed.addEventListener('reset', () => {
        if (current()) void refresh()
      })
      feed.addEventListener('access-ended', () => {
        if (current()) denied()
      })
      feed.onerror = () => {
        if (!current()) return
        close()
        setConnection('订阅中断，正在回查')
        void refresh(undefined, true)
      }
    }
    async function refresh(id?: string, delayed = false) {
      if (!active()) return
      if (!navigator.onLine) return offline()
      if (id !== undefined && id !== selected) {
        close()
        selected = id
        revision = 0
        setView(null)
        setMessage('')
        setRetry(null)
        setConnection('正在核对演练权限…')
      }
      const seq = ++epoch
      window.clearTimeout(timer)
      try {
        const current = await api<View>(base + (selected ? '/' + selected : ''), { signal, lab })
        if (!active() || seq !== epoch) return
        if (selected && (current.run?.id !== selected || current.run.revision < revision)) {
          // 读到旧版本，保留已确认进度并继续回查。
          timer = window.setTimeout(() => void refresh(), 2000)
          return
        }
        selected = current.run?.id ?? ''
        revision = current.run?.revision ?? 0
        setView(current)
        setError('')
        setRetry((old) => (old?.rev === undefined || old.rev === revision ? old : null))
        if (!stream) {
          setConnection(delayed ? '已回查，正在重连' : '正在连接进度…')
          if (delayed) timer = window.setTimeout(connect, 2000)
          else connect()
        }
      } catch (e) {
        if (active() && seq === epoch) restricted(e) ? denied() : offline()
      }
    }
    async function send(command: Command) {
      if (!active() || sending) return
      const { url, body, rev, key } = command
      sending = true
      setBusy(true)
      setMessage('')
      setRetry(null)
      try {
        const receipt = await api<{ run_id: string }>(url, {
          signal, lab, token: ctx.user.csrf_token, body, revision: rev, key, active: true,
        })
        if (active()) await refresh(receipt.run_id)
      } catch (e) {
        if (!active()) return
        if (restricted(e)) return denied()
        if (e instanceof Failure && e.status < 500) {
          setMessage(e.status === 412 ? '计划或状态已变化，请核对最新内容后再决定。' : e.message)
        } else {
          setRetry(command)
          setMessage('未收到操作回执，请先核对当前进度。再次提交原操作将沿用同一请求号。')
        }
        await refresh()
      } finally {
        sending = false
        if (active()) setBusy(false)
      }
    }
    const reconnect = () => void refresh()
    owner.current = { refresh, send }
    window.addEventListener('online', reconnect)
    window.addEventListener('offline', offline)
    void refresh()
    return () => {
      window.removeEventListener('online', reconnect)
      window.removeEventListener('offline', offline)
      local.abort()
      owner.current = null
    }
  }, [base, ctx.signal, path, lab])
  return {
    view,
    busy,
    error,
    message,
    connection,
    retry,
    refresh: (id?: string) => void owner.current?.refresh(id),
    submit: (command: Command) => owner.current?.send(command),
  }
}

export function AgentRuns({ ctx, path, lab = false }: { ctx: Context; path: string; lab?: boolean }) {
  const base = path + '/agent-runs'
  const { view, busy, error, message, connection, retry, refresh, submit } = useRun(ctx, path, lab)
  const [showPlan, setShowPlan] = useState(false)
  const [confirmStop, setConfirmStop] = useState(false)
  const run = view?.run
  const [expired, setExpired] = useState(false)
  useEffect(() => {
    setConfirmStop(false)
    if (!run) return
    const left = Date.parse(run.expires_at) - Date.now()
    setExpired(left <= 0)
    if (left > 0) {
      const timer = window.setTimeout(() => setExpired(true), left)
      return () => window.clearTimeout(timer)
    }
  }, [run?.id, run?.revision])
  const send: Send = async (url, body, rev) => {
    setShowPlan(false)
    setConfirmStop(false)
    const same =
      retry &&
      retry.url === url &&
      retry.rev === rev &&
      JSON.stringify(retry.body) === JSON.stringify(body)
    await submit(same ? retry : { url, body, rev, key: crypto.randomUUID() })
  }
  const unavailable =
    run?.branches.filter(
      (b) =>
        b.quality === 'REJECTED' ||
        b.quality === 'UNCOVERED' ||
        b.quality === 'MISSING' ||
        (b.quality === 'PENDING' && final(run)),
    ) ?? []
  const waiting = run?.phase === 'APPROVAL' && run.state === 'WAITING'
  const decisionsDisabled = busy || expired || confirmStop

  return (
    <div className="grid min-w-0 gap-4">
      <div className="sticky top-0 z-10 flex flex-wrap items-center justify-between gap-2 rounded-lg bg-[#144d46] px-4 py-2 text-sm text-white">
        <strong>独立演练 · 合成材料 · 模拟判断与额度</strong>
        <span role="status">{connection}</span>
      </div>
      <Section
        title="智能体运行"
        sub="不调用真实模型或法宝，不外发材料，不写入案件事实。"
        action={
          run && (
            <div className="flex flex-wrap gap-2">
              <Button disabled={busy} onClick={() => refresh()}>
                刷新进度
              </Button>
              <Button disabled={busy} onClick={() => setShowPlan(!showPlan)}>
                {showPlan ? '收起计划' : '查看演练计划'}
              </Button>
            </div>
          )
        }
      >
        {error && (
          <div role="alert">
            <Notice tone="red">
              {error}{' '}
              {connection === '已停止订阅' ? (
                <Button onClick={() => ctx.open('/cases')}>返回案件列表</Button>
              ) : (
                <Button onClick={() => refresh()}>重新读取</Button>
              )}
            </Notice>
          </div>
        )}
        {view && message && (
          <div className="mb-3" role="alert">
            <Notice>
              {message}
              {retry && (
                <Button disabled={busy} onClick={() => void submit(retry)}>
                  重试原操作
                </Button>
              )}
            </Notice>
          </div>
        )}
        {view && (!run || showPlan) && (
          <div className="grid gap-3">
            <h3 className="font-semibold">{view.plan.scope}</h3>
            <div className="grid gap-2 rounded-lg bg-[#f4f7f5] p-3 md:grid-cols-3">
              {Object.values(view.sources).map((s) => (
                <Evidence key={s.version} source={s} />
              ))}
            </div>
            <ol className="grid grid-cols-2 gap-2 sm:grid-cols-3">
              {Object.entries(view.labels).map(([key, n]) => (
                <li key={key}>
                  <span className="mr-2 text-xs text-muted">{key}</span>
                  {n}
                </li>
              ))}
            </ol>
            <p className="text-sm text-muted">
              初查预占 {view.plan.estimate} 个模拟单位，每次运行上限 {view.plan.limit}。每阶段最多{' '}
              {view.plan.timeout} 秒。初查结束或到期后汇总，专项需另行批准，最多一批。
            </p>
            <div>
              <Button
                tone="primary"
                disabled={busy || !!(run && !final(run)) || !!retry}
                onClick={() => void send(base, { signature: view.signature })}
              >
                确认并启动初查
              </Button>
            </div>
          </div>
        )}
      </Section>
      {view && run && (
        <>
          <Section
            title={
              labels[final(run) || run.state === 'BLOCKED' ? run.state : run.phase] || '运行进度'
            }
            sub={
              '运行编号 ' +
              run.id.slice(0, 8) +
              ' · 第 ' +
              run.revision +
              ' 版 · ' +
              stamp(run.created_at)
            }
            action={
              <select
                className="max-w-full rounded border p-2 text-sm"
                aria-label="运行历史"
                value={run.id}
                disabled={busy}
                onChange={(e) => {
                  setShowPlan(false)
                  setConfirmStop(false)
                  refresh(e.target.value)
                }}
              >
                {view.history.map((r) => (
                  <option key={r.id} value={r.id}>
                    {stamp(r.created_at)} · {r.id.slice(0, 6)}
                  </option>
                ))}
              </select>
            }
          >
            <div className="grid gap-3 text-sm md:grid-cols-3">
              {(
                [
                  [
                    '已执行',
                    run.branches.filter((b) => !!b.finished_at && b.state !== 'CANCELLED').length,
                  ],
                  ['校验通过', run.branches.filter((b) => b.quality === 'PASSED').length],
                  ['律师已复核', run.branches.filter((b) => !!b.review).length],
                ] as const
              ).map(([name, n]) => (
                <div key={name} className="rounded-lg bg-[#f2f6f3] px-4 py-3">
                  <div className="mb-2 flex justify-between">
                    <span>{name}</span>
                    <strong>
                      {n} / {run.branches.length}
                    </strong>
                  </div>
                  <progress
                    aria-label={name}
                    className="block h-1.5 w-full accent-[#236b5c]"
                    value={n}
                    max={run.branches.length}
                  />
                </div>
              ))}
            </div>
            <div className="mt-4 grid gap-3">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <p>
                  模拟单位 · 已用 {run.budget.used}　预占 {run.budget.held}　待核{' '}
                  {run.budget.pending}　上限 {run.budget.limit}
                </p>
                {!final(run) && (
                  <div className="flex flex-wrap gap-2">
                    {run.state === 'BLOCKED' &&
                      run.reason === 'BUDGET' &&
                      run.decision === 'approve' && (
                        <Button
                          disabled={decisionsDisabled}
                          onClick={() =>
                            void send(path + '/ai-runs/' + run.id + '/resume', {}, run.revision)
                          }
                        >
                          重新核对额度并恢复
                        </Button>
                      )}
                    {confirmStop && (
                      <Button disabled={busy} onClick={() => setConfirmStop(false)}>
                        继续运行
                      </Button>
                    )}
                    <Button
                      tone="danger"
                      disabled={busy}
                      onClick={() =>
                        confirmStop
                          ? void send(path + '/ai-runs/' + run.id + '/cancel', {}, run.revision)
                          : setConfirmStop(true)
                      }
                    >
                      {confirmStop ? '确认取消，不再恢复' : '取消本次运行'}
                    </Button>
                  </div>
                )}
              </div>
              {run.budget.pending > 0 && (
                <Notice>部分模拟用量回执待核，已保留占用。请勿重复提交。</Notice>
              )}
              {confirmStop && (
                <Notice>取消会停止剩余核查，不能恢复本次运行。已用额度仍按实际执行登记。</Notice>
              )}
              {run.reason && run.state !== 'CANCELLED' && (
                <Notice>{labels[run.reason] || '仍有未覆盖项，请逐项检查执行记录。'}</Notice>
              )}
              {run.state === 'CANCELLED' && (
                <Notice>本次运行已取消。未完成的分支不会继续执行。</Notice>
              )}
              {expired && !final(run) && (
                <Notice>演练授权已到期，不能继续批准或恢复。请刷新进度核对。</Notice>
              )}
              {!!unavailable.length && (
                <Notice>
                  <strong>未覆盖或校验未通过 · {unavailable.length} 项</strong>
                  <ul>
                    {unavailable.map((b) => (
                      <li key={b.unit_id}>
                        {labels[b.phase]} · {view.labels[b.skill]} ·{' '}
                        {b.quality === 'REJECTED'
                          ? '校验未通过，已隔离'
                          : b.quality === 'MISSING'
                            ? '必要输入缺失，未核查'
                            : labels[b.reason || run.reason || ''] || '未核查，需人工核对'}
                      </li>
                    ))}
                  </ul>
                </Notice>
              )}
              {run.phase === 'REVIEW' && (
                <p className="text-muted">
                  请逐项核对合成原文并选择理由。采纳只记录演练意见，退回不追加专项。再次提交会保留此前意见。
                </p>
              )}
            </div>
          </Section>
          {(waiting || !!run.decision) && (
            <Section
              title={
                waiting
                  ? '是否追加一次专项核查？'
                  : run.decision === 'skip'
                    ? '已跳过专项'
                    : '已批准专项'
              }
              sub={
                waiting
                  ? '待主办决定，等待期间不占用执行槽。'
                  : run.decision === 'skip'
                    ? '保留初查发现，未新增专项任务或预占。'
                    : run.batch
                      ? '专项已派发 1 批 · ' + run.batch.slice(0, 8)
                      : run.state === 'CANCELLED'
                        ? '本次运行已取消，未派发专项。'
                        : '已保存决定，尚未派发。请核对运行状态与可用额度。'
              }
            >
              <div className="grid gap-3">
                <p>
                  {
                    run.branches.find(
                      (b) => b.phase === 'INITIAL' && b.skill === 'C05' && b.quality === 'PASSED',
                    )?.finding?.text
                  }{' '}
                  其他渠道代收仍待核实。
                </p>
                <Evidence source={view.sources.chat} />
                <ul className="grid gap-2">
                  {run.targets.map((t) => (
                    <li className="rounded-lg bg-[#f4f7f5] p-3" key={t.key}>
                      <strong>{view.labels[t.key]}</strong> · {t.question}
                    </li>
                  ))}
                </ul>
                <p className="text-sm text-muted">
                  建议在三份合成材料中复查 {run.targets.length} 项，预计占用 {run.targets.length}{' '}
                  个模拟单位，最长 {view.plan.timeout} 秒。完成或到期后停止，后续线索转人工核查。
                </p>
                {waiting && (
                  <>
                    <p>授权截至 {stamp(run.expires_at)}。跳过后直接进入复核，不再追加专项。</p>
                    <div className="flex flex-wrap gap-2">
                      <Button
                        disabled={decisionsDisabled}
                        tone="primary"
                        onClick={() =>
                          void send(
                            base + '/' + run.id + '/decision',
                            { choice: 'approve', summary: run.summary },
                            run.revision,
                          )
                        }
                      >
                        批准专项核查
                      </Button>
                      <Button
                        disabled={decisionsDisabled}
                        onClick={() =>
                          void send(
                            base + '/' + run.id + '/decision',
                            { choice: 'skip', summary: run.summary },
                            run.revision,
                          )
                        }
                      >
                        跳过专项
                      </Button>
                    </div>
                  </>
                )}
              </div>
            </Section>
          )}
          {['INITIAL', 'FOLLOWUP'].map((phase) => {
            const items = run.branches.filter((b) => b.phase === phase)
            return (
              items.length > 0 && (
                <Section
                  key={phase}
                  title={labels[phase] + ' · ' + items.length + ' 项'}
                  sub="合成判断仅供演练。展开记录可对照原文及时间。"
                >
                  <div className="grid gap-3 xl:grid-cols-2">
                    {items.map((b) => (
                      <Result
                        key={b.unit_id}
                        row={b}
                        title={view.labels[b.skill]}
                        run={run}
                        send={send}
                        busy={busy || !!retry}
                        base={base}
                      />
                    ))}
                  </div>
                </Section>
              )
            )
          })}
        </>
      )}
    </div>
  )
}
