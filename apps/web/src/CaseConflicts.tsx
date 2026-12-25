import { useEffect, useMemo, useRef, useState } from 'react'
import { api, Failure, type PlanProgress } from './api'
import { type Props, type Row, link, stamp } from './organize'
import { markLabel } from './parsing'
import { Badge, Button, Notice, Section } from './ui'

type Pair = { facts: string[]; kinds: string[]; basis: string }
type Report = {
  model: string | null
  count: number
  comparisons: number
  truncated: number
  pairs: Pair[]
}
const pairKey = (ids: string[]) => [...ids].sort().join('/')
const descriptions: Record<string, string> = {
  金额: '核对币种、分期和款项口径',
  时间: '核对是否为同一事件的发生日期',
  主体: '核对姓名和当事人角色',
  陈述: '核对肯定、否定的对象和上下文',
  履行情况: '区分承诺与实际履行',
  事件经过: '核对支付方式、款项性质或事件经过',
}

type Job = {
  state: 'idle' | 'recoverable' | 'running' | 'failed' | 'stale' | 'done'
  id?: string
  restoring?: boolean
  started?: number
  finished?: number
  report?: Report
  stage?: PlanProgress['stage'] | 'prepare'
  done?: number
  total?: number
}

function Progress({ job }: { job: Job }) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [])
  const seconds = Math.max(0, Math.floor(now / 1000) - (job.started ?? 0))
  const { stage, done = 0, total = 0 } = job
  const label = stage === 'compare'
    ? done ? '本地模型已编码 ' + done + ' / ' + total + ' 条事实' : '正在加载本地模型并处理首批事实，共 ' + total + ' 条'
    : stage === 'group' ? '核对差异 · ' + done.toLocaleString('zh-CN') + ' / ' + total.toLocaleString('zh-CN') + ' 对'
    : stage === 'verify' ? '已比对 ' + done.toLocaleString('zh-CN') + ' 对，正在复核权限与版本'
    : '核对材料与访问权限'
  return <div className="grid gap-2 rounded-lg border border-line bg-paper p-4" role="status" data-scan-id={job.id}>
    <div className="flex flex-wrap justify-between gap-2">
      <strong className="text-teal">{job.restoring ? '正在恢复上次核查 · ' : ''}{label}</strong>
      <span className="text-sm tabular-nums">已用 {Math.floor(seconds / 60)} 分 {seconds % 60} 秒</span>
    </div>
    <progress className="w-full accent-teal" aria-label="全案冲突核查进度" value={done || undefined} max={total || 1} />
    <small>核查在后台继续，可切换窗口或刷新，回来后自动恢复进度。</small>
  </div>
}

export default function CaseConflicts({ data, ctx, base, send, busy, locate, lost }: Props & { lost: () => void }) {
  const [job, setJob] = useState<Job>()
  const report = job?.report
  const running = job?.state === 'running'
  const [error, setError] = useState('')
  const [filter, setFilter] = useState('')
  const [review, setReview] = useState('')
  const [page, setPage] = useState(0)
  const start = useRef<() => void>(() => {})
  const { records, parts, files, history, eligible } = useMemo(() => {
    const records = new Map(data.records.map(r => [r.id, r]))
    const parts = new Map(data.records.filter(r => r.kind === 'entry').flatMap(r => r.parts.map(p => [p.id, p] as const)))
    const files = new Map(data.items.map(d => [d.id, d]))
    const history = new Map<string, Row[]>()
    for (const r of data.records) {
      if (!r.case_pair) continue
      const key = pairKey(r.case_pair)
      if (!history.has(key)) history.set(key, [])
      history.get(key)!.push(r)
    }
    return { records, parts, files, history, eligible: new Set(data.conflict_facts) }
  }, [data])
  const pairs = useMemo(() => {
    const list = new Map<string, Pair>()
    for (const p of report?.pairs ?? []) list.set(pairKey(p.facts), p)
    for (const [key, versions] of history) {
      const r = versions.find(x => x.current)
      if (r && !list.has(key)) list.set(key, { facts: r.case_pair!, kinds: r.kinds!, basis: '已登记' })
    }
    return [...list].map(([key, pair]) => {
      const versions = history.get(key) ?? []
      const current = versions.find(r => r.current)
      const stale = !!current?.impact || !pair.facts.every(id => eligible.has(id))
      return { key, ...pair, versions, current, stale }
    })
  }, [history, report, eligible])
  const visible = pairs.filter(p =>
    (!filter || p.kinds.includes(filter)) &&
    (!review || (review === 'new' ? !p.current : review === 'saved' ? !!p.current : p.stale)),
  )
  const pages = Math.max(1, Math.ceil(visible.length / 6))
  const index = Math.min(page, pages - 1)
  useEffect(() => {
    if (eligible.size < 2) {
      setJob({ state: 'idle' })
      return
    }
    const controller = new AbortController()
    const signal = AbortSignal.any([controller.signal, ctx.signal])
    let pending = false, recovering = false, active = false
    let timer: number | undefined
    function request(mode?: 'start' | 'recover') {
      return api<Job>(base + '/organization/facts/' + (mode ? 'check-conflicts' : 'conflict-status'), {
        signal, token: ctx.user.csrf_token, active: mode === 'start',
        body: { version: data.version, mode },
      })
    }
    async function refresh(manual = false) {
      if (pending || signal.aborted) return
      clearTimeout(timer)
      pending = true
      if (manual) {
        active = true
        setPage(0)
        setReview('')
        setFilter('')
        setError('')
        setJob({ state: 'running', started: Math.floor(Date.now() / 1000) })
      }
      try {
        let next = await request(manual ? 'start' : undefined)
        if (signal.aborted) return
        if (next.state === 'recoverable' && !recovering) {
          recovering = active = true
          setJob({ state: 'running', restoring: true, started: Math.floor(Date.now() / 1000) })
          next = await request('recover')
          if (signal.aborted) return
        }
        setJob(next)
        setError(next.state === 'failed' || next.state === 'stale' || (active && next.state === 'idle')
          ? '上次核查未完成或依据已变化，请重新核查。已登记的处理意见不受影响。' : '')
        active = next.state === 'running'
        if (active) timer = window.setTimeout(() => void refresh(), 2000)
      } catch (e) {
        if (signal.aborted) return
        if (e instanceof Failure && [401, 403, 404, 412].includes(e.status)) return lost()
        setError('暂时无法读取进度，正在自动重连，请勿重复启动。')
        timer = window.setTimeout(() => void refresh(), 3000)
      } finally {
        pending = false
      }
    }
    const resume = () => { if (!document.hidden) void refresh() }
    start.current = () => void refresh(true)
    window.addEventListener('focus', resume)
    document.addEventListener('visibilitychange', resume)
    void refresh()
    return () => {
      clearTimeout(timer)
      controller.abort()
      window.removeEventListener('focus', resume)
      document.removeEventListener('visibilitychange', resume)
    }
  }, [ctx.signal, base, data.version, eligible.size])
  function side(id: string, i: number) {
    const fact = records.get(id)
    if (!fact) return <Notice key={id}>该版本已不可见，请重新核查。</Notice>
    const p = records.get(fact.prop)
    return <div key={id} className="grid min-w-0 content-start gap-2 rounded-lg bg-paper p-3 text-sm">
      <span><Badge>事实 {i + 1} · {fact.state}</Badge></span>
      <strong>{fact.statement}</strong>
      <span className="text-muted">{[p?.subject, p?.event, fact.amount && fact.amount + ' 元'].filter(Boolean).join(' · ')}</span>
      {fact.uses.map(uid => {
        const u = records.get(uid)
        const ref = u && parts.get(u.ref)
        if (!u || !ref) return <small key={uid}>引用已失效</small>
        return <div key={uid} className="grid min-w-0 gap-1 border-t border-line pt-2">
          <small>{files.get(ref.item_id)?.original_name} · {markLabel(ref)} · {u.direction} · {u.state}</small>
          <blockquote className="max-h-36 overflow-auto whitespace-pre-wrap">{u.quote}</blockquote>
          <button type="button" disabled={busy} className={link + ' text-left'} onClick={() => locate(u.ref)}>
            定位事实 {i + 1} 原文 ↗
          </button>
        </div>
      })}
    </div>
  }
  return <div className="col-span-full min-w-0" data-case-conflicts={eligible.size >= 2 ? '' : undefined}>
    <Section title="全案冲突核查" sub="跨命题、跨材料比对，不受下方所选命题限制。">
      <div className="grid min-w-0 gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <Button tone="primary" disabled={!job || running || busy || eligible.size < 2} onClick={() => start.current()}>
            {running ? '正在核查全案…' : 'AI 一键全案冲突核查'}
          </Button>
          <strong>可核查 {eligible.size} 条事实</strong>
          <span className="text-sm text-muted">金额、时间、主体、陈述、履行情况及事件经过</span>
        </div>
        <small className="text-muted">仅本地处理有权限且依据有效的事实，含待核候选，排除已驳回和已替代版本。线索需律师核实，核查不会改写事实。</small>
        {eligible.size < 2 && <small>至少需要两条可核查事实，请先在事实账本核对事实和依据。</small>}
        {!job && <span role="status">正在读取上次核查进度…</span>}
        {running && <Progress job={job} />}
        {error && <Notice tone="red">{error}</Notice>}
        {report && <div role="status" data-scan-id={job.id} className="grid gap-2">
          <strong>已核查 {report.count} 条事实 · 比对 {report.comparisons.toLocaleString('zh-CN')} 对 · 本次发现 {report.pairs.length} 条线索</strong>
          {report.model ? <small>本地 BGE-M3 为每条事实查找最相近的陈述，规则逐对核对差异。
            {report.truncated > 0 && report.truncated + ' 条较长，模型仅取前 1000 字。'}</small>
            : <Notice>本地模型忙或不可用，本次仅完成规则比对。可稍后重试语义核查。</Notice>}
          <small>{job.restoring && '已按上次核查范围重新计算。'}{job.finished && '完成于 ' + new Date(job.finished * 1000).toLocaleString('zh-CN') + '。'}清单在本机保留 6 小时，已登记的处理意见单独保存。未提示的内容仍需人工核对。</small>
        </div>}
        {!!pairs.length && <>
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <strong>复核清单 · {visible.length} 条</strong>
            <select className="field !w-auto" aria-label="筛选差异类型" value={filter}
              onChange={e => { setFilter(e.target.value); setPage(0) }}>
              <option value="">全部类型</option>
              {Object.keys(descriptions).map(k => <option key={k}>{k}</option>)}
            </select>
            <select className="field !w-auto" aria-label="筛选处理情况" value={review}
              onChange={e => { setReview(e.target.value); setPage(0) }}>
              <option value="">全部状态</option><option value="new">未登记</option>
              <option value="saved">已登记</option><option value="stale">需重新核查</option>
            </select>
            {pages > 1 && <>
              <Button disabled={!index} onClick={() => setPage(index - 1)}>上一页</Button>
              {index + 1} / {pages}
              <Button disabled={index + 1 >= pages} onClick={() => setPage(index + 1)}>下一页</Button>
            </>}
          </div>
          {visible.slice(index * 6, index * 6 + 6).map(({ key, facts, kinds, basis, versions, current, stale }) =>
            <article aria-label="全案冲突线索" key={key} className="grid min-w-0 gap-3 rounded-xl border border-line p-3">
              <div className="flex flex-wrap items-center gap-2">
                <strong>{kinds.join('、')}差异</strong>
                <Badge tone={stale || !current ? 'amber' : 'neutral'}>{stale ? '需重新核查' : current?.state || '未登记'}</Badge>
                <small>{basis}</small>
              </div>
              <small>{kinds.map(k => descriptions[k]).join('。')}。请先确认是否涉及同一事项。</small>
              <div className="grid min-w-0 gap-3 lg:grid-cols-2">{facts.map(side)}</div>
              {current && <details>
                <summary className={link}>处理历史 · {versions.length} 次</summary>
                {versions.map(r => <p key={r.id} className="mt-2 text-sm">{stamp(r)} · {r.prior_state || r.state} · {r.reason} · {r.scope}</p>)}
              </details>}
              {!stale && <details key={current?.id ?? 'new'}>
                <summary className={link}>{current ? '更新处理意见' : '律师复核与处理'}</summary>
                <form className="mt-2 grid gap-2" onSubmit={async e => {
                  e.preventDefault()
                  const f = e.currentTarget
                  const result = await send('facts/conflict-decisions', {
                    version: data.version, facts, kinds, ...Object.fromEntries(new FormData(f)),
                  }, current?.revision ?? 0)
                  if (result) f.reset()
                }}>
                  <label>处理决定<select className="field" name="decision" required defaultValue="">
                    <option value="" disabled>请选择处理决定</option>
                    {['待核查', '仍存在争议', '已有解释', '排除冲突', '律师已处理'].map(s => <option key={s}>{s}</option>)}
                  </select></label>
                  <label>处理理由<textarea name="reason" className="field" required maxLength={500} /></label>
                  <label>适用范围<input name="scope" className="field" required maxLength={500} /></label>
                  <Button type="submit" disabled={busy || running} tone="primary">保存处理意见</Button>
                </form>
              </details>}
            </article>,
          )}
        </>}
      </div>
    </Section>
  </div>
}
