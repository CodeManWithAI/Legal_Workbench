import { useEffect, useState } from 'react'
import { Badge, Button, Empty, Notice, Section } from './ui'
import { EvidenceSources, type EvidenceProps, type Source } from './EvidenceSources'
import type { Props } from './organize'
import {
  skills, useMining, type Branch, type Citation, type Finding, type Plan, type Run, type Send,
} from './mining'

const states = {
  RUNNING: '执行中', WAITING: '待决定专项', REVIEW: '可复核', CANCELLED: '已取消', STALE: '依据已变化',
}
const outcomes = {
  QUEUED: '排队中', RUNNING: '核查中', FOUND: '有发现', NO_HIT: '已查无命中',
  UNCOVERED: '未覆盖', PARTIAL: '部分完成', CANCELLED: '已取消',
}
type MiningProps = EvidenceProps & Pick<Props, 'send' | 'busy'> & {
  openFact: (id: string) => void
  arrange: () => void
}
type Controls = { workspace: MiningProps; send: Send; busy: boolean }
const stamp = (time: string) => new Date(time).toLocaleString('zh-CN')

function MiningPlan({ plan, workspace, send, busy }: Controls & { plan: Plan }) {
  const [question, setQuestion] = useState('')
  const [model, enableModel] = useState(false)
  const [confirmed, confirm] = useState(false)
  const useModel = model && plan.model_available
  return (
    <Section title="核对挖掘计划" sub="仅处理本案获准、已纳入的原文。六路独立初查完成后，主办可批准一批专项。">
      {!plan.sources.length ? (
        <Empty>没有可查的本案片段。请先核对来源、复核原文并记录纳入决定。</Empty>
      ) : (
        <fieldset className="grid min-w-0 gap-4" disabled={busy}>
          <label className="grid gap-2 font-medium">待证事项
            <textarea className="field font-normal" rows={2} value={question} maxLength={500}
              placeholder="例如，出借人是否已足额交付约定的借款？"
              onChange={e => { setQuestion(e.target.value); confirm(false) }} />
          </label>
          <details className="rounded-lg border border-line p-3">
            <summary className="text-teal font-medium">
              查看输入原文 · 本次 {plan.sources.length} / {plan.eligible} 段 · 快照 {plan.version.slice(0, 10)}
            </summary>
            <div className="mt-3 max-h-96 overflow-auto">
              <EvidenceSources sources={plan.sources} workspace={workspace} />
            </div>
          </details>
          {!!plan.omitted && <Notice>有 {plan.omitted} 段未纳入本次运行，仍需单独核对。</Notice>}
          <div className="grid gap-2">
            <strong>执行方式 · 本机处理，外部费用 0 元</strong>
            <div className="grid grid-cols-2 gap-2 md:grid-cols-3">
              {Object.entries(skills).map(([id, label]) => (
                <div key={id} className="flex flex-wrap items-center gap-2 rounded-lg bg-[#f3f3fa] p-3">
                  <span className="font-mono text-muted">{id}</span>{label}
                </div>
              ))}
            </div>
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={useModel} disabled={!plan.model_available}
                onChange={e => { enableModel(e.target.checked); confirm(false) }} />
              在本地规则之外，使用本机 BGE-M3 辅助核查证据关联
            </label>
            {!plan.model_available && <p className="text-muted">本机模型不可用，当前仅可使用本地规则。</p>}
            <p className="text-muted">初查 6 项，专项最多追加 2 项。每次运行上限 {plan.limit} 项。</p>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line pt-4">
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={confirmed} onChange={e => confirm(e.target.checked)} />
              已核对待证事项、原文范围与执行方式
            </label>
            <Button tone="primary" disabled={busy || !question.trim() || !confirmed}
              onClick={() => send('start', {
                question: question.trim(), mode: useModel ? 'bge' : 'rules', version: plan.version,
              })}>
              确认并启动本案初查
            </Button>
          </div>
        </fieldset>
      )}
    </Section>
  )
}

function references(refs: Citation[], sources: Source[]) {
  return refs.flatMap(ref => {
    const source = sources.find(s => s.id === ref.id)
    return ref.quote && source?.quote.includes(ref.quote) ? [{ ...source, excerpt: ref.quote }] : []
  })
}

function FactLink({ workspace, run, finding, branch, index, busy }: {
  workspace: MiningProps; run: Run; finding: Finding; branch: string; index: number; busy: boolean
}) {
  if (finding.proposition) return (
    <Button disabled={busy} onClick={() => workspace.openFact(finding.proposition!)}>
      查看已送核命题
    </Button>
  )
  const entries = workspace.data.records.filter(
    r => r.kind === 'entry' && r.current && !r.impact && r.state === '已确认',
  )
  const choices = finding.refs.map(ref => entries.flatMap(entry =>
    entry.parts.filter(p => p.unit_id === ref.id && p.quote.includes(ref.quote))
      .map(p => ({ ref: p.id, title: entry.title })),
  ))
  if (choices.some(parts => !parts.length)) return (
    <div className="grid justify-items-start gap-2">
      <Notice>部分引用尚无有效证据条目。请先确认全部引用的条目，再回来送核。</Notice>
      <Button disabled={busy} onClick={workspace.arrange}>前往拆分与归并</Button>
    </div>
  )
  return (
    <details className="border-t border-line pt-3">
      <summary className="font-semibold text-teal">转为事实候选</summary>
      <form className="mt-3 grid min-w-0 gap-3" onSubmit={async e => {
        e.preventDefault()
        const data = new FormData(e.currentTarget)
        const id = await workspace.send('mining/' + run.id + '/fact', {
          branch_id: branch, index, statement: data.get('statement'),
          subject: data.get('subject'), event: data.get('event'),
          sources: choices.map((_, i) => ({
            ref: data.get('ref' + i), direction: data.get('direction' + i),
          })),
        }, run.revision)
        if (id) workspace.openFact(id)
      }}>
        <p className="text-muted">送核会保留全部引文。请区分材料记载与实际经过，律师核验后才能确认事实。</p>
        <label>候选事实表述
          <textarea className="field" rows={3} required name="statement" maxLength={1000}
            defaultValue={finding.text} />
        </label>
        <div className="grid gap-2 sm:grid-cols-2">
          <label>涉及主体（可选）<input name="subject" className="field" maxLength={100} /></label>
          <label>原始时间表述（可选）<input name="event" className="field" maxLength={300} /></label>
        </div>
        {choices.map((parts, i) => (
          <div key={i} className="grid min-w-0 gap-2 sm:grid-cols-[minmax(0,1fr)_7rem]">
            <label className="min-w-0">引用 {i + 1} · 证据条目
              <select className="field" name={'ref' + i} required>
                {parts.map(p => <option key={p.ref} value={p.ref}>{p.title}</option>)}
              </select>
            </label>
            <label>拟定用途 {i + 1}
              <select className="field" name={'direction' + i}>
                <option>待核</option><option>正向</option><option>反向</option>
              </select>
            </label>
          </div>
        ))}
        <Button type="submit" disabled={busy} tone="primary">送至事实账本核验</Button>
      </form>
    </details>
  )
}

function FindingCard({ finding, sources, run, branch, index, workspace, busy, send }: Controls & {
  finding: Finding; sources: Source[]; run: Run; branch: string; index: number
}) {
  const [reason, setReason] = useState('')
  const reviewable = run.state === 'REVIEW'
  const citations = references(finding.refs, sources)
  const valid = citations.length > 0 && citations.length === finding.refs.length
  return (
    <article className="grid min-w-0 gap-3 rounded-lg border border-line p-4">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={finding.review ? 'green' : 'amber'}>
          {finding.review ? '已' + finding.review.decision : '待核线索'}
        </Badge>
        <strong>发现 {index + 1}</strong>
      </div>
      <p className="leading-6 [overflow-wrap:anywhere]">{finding.text}</p>
      {valid ? <EvidenceSources sources={citations} workspace={workspace} />
        : <Notice>当前引用不完整，暂不可复核。请刷新并核对材料版本。</Notice>}
      {finding.review && (
        <p className="break-words text-muted">{stamp(finding.review.at)} · 复核理由 · {finding.review.reason}</p>
      )}
      {reviewable && run.fact_link && valid && finding.review?.decision === '采纳' && (
        <FactLink {...{ workspace, run, finding, branch, index, busy }} />
      )}
      {reviewable && valid && !finding.review && (
        <div className="grid min-w-0 gap-2 border-t border-line pt-3">
          <label className="grid gap-1">复核理由
            <textarea rows={2} value={reason} maxLength={300} className="field"
              disabled={busy} onChange={e => setReason(e.target.value)} />
          </label>
          <div className="flex flex-wrap gap-2">
            {['采纳', '驳回', '退回'].map(decision => (
              <Button key={decision} disabled={busy || !reason.trim()}
                tone={decision === '采纳' ? 'primary' : 'plain'}
                onClick={() => send('review', {
                  branch_id: branch, index, decision, reason: reason.trim(),
                })}>{decision}</Button>
            ))}
          </div>
        </div>
      )}
    </article>
  )
}

function Coverage({ sources, branch }: { sources: Source[]; branch: Branch }) {
  const byId = new Map(sources.map(source => [source.id, source]))
  const covered = new Set(branch.covered)
  return (
    <details className="text-muted">
      <summary>已查 {branch.covered.length} 段 · 未覆盖 {branch.uncovered.length} 段</summary>
      <ul className="mt-2 grid max-h-48 gap-1 overflow-auto">
        {[...branch.uncovered, ...branch.covered].map(id => {
          const source = byId.get(id)
          return <li key={id} className="break-words">
            {covered.has(id) ? '已查' : '未覆盖'} · {source ? source.name +
              ' · v' + source.revision + ' · ' + source.quote.slice(0, 42) : '片段暂不可查'}
          </li>
        })}
      </ul>
    </details>
  )
}

function RunProgress({ run, total }: { run: Run; total: number }) {
  const running = run.state === 'RUNNING'
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    if (!running) return
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [running])
  const special = run.branches.some(b => b.phase === 'SPECIAL')
  const phase = special ? '专项' : '初查'
  const jobs = run.branches.filter(b => b.phase === (special ? 'SPECIAL' : 'INITIAL'))
  const active = jobs.filter(b => b.status === 'RUNNING')
  const ended = jobs.filter(b => !['QUEUED', 'RUNNING', 'CANCELLED'].includes(b.status))
  const seconds = Math.max(0, Math.floor((now - Date.parse(run.created_at)) / 1000))
  const full = ended.filter(b => b.covered.length === total && !b.uncovered.length).length
  return (
    <div className="grid gap-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <strong role="status">{phase}进度 · {ended.length} / {jobs.length} 项已结束</strong>
        {running && <span className="text-muted">本次运行已用时 {Math.floor(seconds / 60)} 分 {seconds % 60} 秒</span>}
      </div>
      <div role="progressbar" aria-label={phase + '进度'} aria-valuenow={ended.length}
        aria-valuemin={0} aria-valuemax={jobs.length} className="h-2 overflow-hidden rounded-full bg-line">
        <div className="h-full bg-teal" style={{ width: (100 * ended.length / (jobs.length || 1)) + '%' }} />
      </div>
      {running && <p className="text-teal">{active.length
        ? '核查中 · ' + active.map(b => skills[b.skill] + (
          !special && b.skill === 'C06' && run.mode === 'bge' ? '（本机 BGE-M3）' : ''
        )).join('、')
        : '正在等待分支执行或汇总结果'} · 进度自动刷新</p>}
      {run.state === 'WAITING' && <p className="font-medium text-teal">
        初查已结束。请在下方批准专项核查，或跳过专项进入复核。
      </p>}
      <p className="text-muted">本次输入 {total} 段 · {full} 项已查全部原文 · 范围外 {run.omitted} 段 · 外部费用 0 元</p>
    </div>
  )
}

function Report({ run, plan, ...controls }: Controls & { run: Run; plan: Plan }) {
  const { send, busy, workspace } = controls
  const [selected, select] = useState('')
  const [stopping, stop] = useState(false)
  const active = run.branches.find(b => b.id === selected) ?? run.branches[0]
  const waiting = run.state === 'WAITING'
  if (run.state === 'STALE') return <Notice>原文或授权已变化。旧运行已停止展示，请重新核对计划。</Notice>
  return (
    <>
      <Section title={states[run.state] + ' · ' + run.question}
        sub={stamp(run.created_at) + ' · ' + (run.mode === 'bge' ? '本地规则及 BGE-M3 辅助关联' : '本地规则')}
        action={(run.state === 'RUNNING' || waiting) && (
          <div className="flex flex-wrap gap-2">
            {stopping && <Button disabled={busy} onClick={() => stop(false)}>继续核查</Button>}
            <Button tone="danger" disabled={busy}
              onClick={() => stopping ? send('cancel', {}) : stop(true)}>
              {stopping ? '确认取消，不再派发' : '取消挖掘'}
            </Button>
          </div>
        )}>
        <RunProgress run={run} total={plan.sources.length} />
        {run.decision && <p className="mt-2 font-medium text-teal">
          {run.decision === 'approve' ? '已批准专项' : '已跳过专项'}
          {run.batch_id && ' · 批次 ' + run.batch_id.slice(0, 8)}
        </p>}
      </Section>
      {waiting && (
        <Section title="专项核查建议" sub="限本次输入，最多追加一批。请先核对触发依据。">
          {run.suggestions.map(s => (
            <details key={s.skill} className="mb-2 rounded-lg border border-line p-3">
              <summary>{skills[s.skill]} · {s.question}</summary>
              <EvidenceSources workspace={workspace} sources={references(s.refs, plan.sources)} />
            </details>
          ))}
          <div className="mt-4 flex flex-wrap gap-2">
            <Button disabled={busy || stopping} tone="primary"
              onClick={() => send('decision', { choice: 'approve' })}>批准专项核查</Button>
            <Button disabled={busy || stopping} onClick={() => send('decision', { choice: 'skip' })}>跳过专项</Button>
          </div>
        </Section>
      )}
      <Section title="核查进度与发现" sub="选择分支核对原文与覆盖范围。采纳仅记录复核意见，不写入已确认事实。">
        <div className="grid items-start gap-4 lg:grid-cols-[16rem_minmax(0,1fr)]">
          <div className="grid min-w-0 gap-2 sm:grid-cols-2 lg:grid-cols-1">
            {run.branches.map(b => (
              <button key={b.id} aria-pressed={active?.id === b.id}
                className="grid gap-2 rounded-lg border border-line p-3 text-left hover:border-teal aria-pressed:border-teal aria-pressed:bg-[#eef0ff]"
                onClick={() => select(b.id)}>
                <strong>{b.phase === 'SPECIAL' ? '专项' : '初查'} · {b.skill} {skills[b.skill]}</strong>
                <span className="flex flex-wrap items-center justify-between gap-1">
                  <Badge tone={b.status === 'FOUND' ? 'green' :
                    ['PARTIAL','UNCOVERED'].includes(b.status) ? 'amber' : 'neutral'}>{outcomes[b.status]}</Badge>
                  <span className="text-muted">{b.findings.length} 条发现</span>
                </span>
              </button>
            ))}
          </div>
          {active && (
            <div key={active.id} className="grid min-w-0 gap-3">
              <h3 className="font-semibold">{skills[active.skill]} · {outcomes[active.status]}</h3>
              {active.engine && <p className="text-muted">实际方法 · {active.engine === 'rules' ? '本地规则' : active.engine}</p>}
              {active.started_at && <p className="text-muted">
                开始 {stamp(active.started_at)} · 已尝试 {active.attempts} 次
                {active.finished_at && ' · 结束 ' + stamp(active.finished_at)}
              </p>}
              {active.reason && <Notice>{active.reason}</Notice>}
              <Coverage sources={plan.sources} branch={active} />
              {active.findings.map((item, index) => <FindingCard key={index}
                {...controls} finding={item} sources={plan.sources} run={run}
                index={index} branch={active.id} />)}
            </div>
          )}
        </div>
      </Section>
    </>
  )
}

export default function EvidenceMining(workspace: MiningProps) {
  const { view, busy, error, notice, retry, send, refresh, planning, setPlanning } = useMining(workspace)
  const run = view?.run
  const controls = { busy: busy || workspace.busy, send, workspace }
  return (
    <div className="grid min-w-0 gap-4 [overflow-wrap:anywhere]">
      <div className="flex flex-wrap items-center gap-2">
        <strong className="mr-auto text-teal">本案原文 · 本机处理 · 不外发</strong>
        {view && view.history.length > 0 && (
          <select aria-label="挖掘运行历史" className="field !w-auto max-w-full min-w-0" disabled={busy}
            value={run?.id} onChange={e => refresh(e.target.value)}>
            {view.history.map(row => <option key={row.id} value={row.id}>
              {stamp(row.created_at)} · {states[row.state]} · {row.id.slice(0, 8)}
            </option>)}
          </select>
        )}
        {run && !['RUNNING', 'WAITING'].includes(run.state) && (
          <Button disabled={busy} onClick={() => setPlanning(!planning)}>
            {planning ? '返回运行结果' : '新建挖掘计划'}
          </Button>
        )}
        <Button disabled={busy} onClick={() => refresh()}>刷新进度</Button>
      </div>
      {error && <Notice tone="red">{error}</Notice>}
      {notice && <Notice>{notice} {retry && <Button disabled={busy} onClick={retry}>重试原操作</Button>}</Notice>}
      {!view && !error && <p role="status">正在核对本案权限和输入版本…</p>}
      {view && (planning || !run ?
        <MiningPlan key={view.plan.version} plan={view.plan} {...controls} /> :
        <Report key={run.id} run={run} plan={view.plan} {...controls} />)}
    </div>
  )
}
