import { useEffect, useState } from 'react'
import { api } from './api'
import { localDate, showDate } from './case-api'
import { Field } from './Controls'
import { StrategyPage } from './Strategy'
import { Hearing } from './Hearing'
import { ArgumentReview, phases } from './ArgumentReview'
import { EvidenceSources, type EvidenceProps } from './EvidenceSources'
import { SourceLink } from './LegalCitations'
import { Badge, Button, Empty, Notice, Section } from './ui'
import { useArguments, type Options, type Anchor, type Difference, type Report } from './useArguments'
import type { Row } from './useReasoning'

type Props = EvidenceProps & { initialRow: string; matrix: (id: string) => void }
type Actions = ReturnType<typeof useArguments>
const block = 'grid min-w-0 content-start gap-3 rounded-lg border border-line p-4'
const kinds = { element: '要件', evidence: '原文', law: '法源', fact: '已核事实' }
const states: Record<string, string> = {
  QUEUED: '排队中', RUNNING: '起稿中', PAUSED: '已暂停', CANCELLED: '已取消',
  BLOCKED: '受阻', FAILED: '执行失败', AWAITING_REVIEW: '待复核', STALE: '需复核',
  WAITING_CONSENT: '待核准', PENDING_COST: '待核账', DRAFT: '草稿',
  APPROVED: '已批准', RESERVED: '保留争议底稿', SUCCEEDED: '已完成', SKIPPED: '已跳过', WAITING: '等待前序',
}
const controls: Record<string, string> = { pause: '暂停', resume: '继续', cancel: '取消运行' }

function Differences({ rows }: { rows: Difference[] }) {
  if (!rows?.length) return null
  return <section className="grid min-w-0 gap-2 rounded-lg border border-line p-3" aria-label="待核差额">
    <h3 className="font-bold">待核差额</h3>
    {rows.map(row => {
      const [whole, fraction] = row.difference_yuan.split('.')
      const amount = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + (fraction === '00' ? '' : '.' + fraction)
      return <div key={row.element} className="flex flex-wrap items-center gap-2">
        <Badge tone="amber">{row.element} · 待核</Badge>
        <strong className="tabular-nums">{amount} 元</strong>
        {row.refs.map(ref => <button type="button" key={ref} className="rounded bg-paper px-2 py-1 text-teal underline"
          onClick={() => document.getElementById('source-' + ref)?.focus()}>核对 {ref}</button>)}
      </div>
    })}
    <p className="text-sm text-muted">系统按两份材料记载的金额计算。请核对是否为同一笔交易，差额不能证明实际交付或欠款。</p>
  </section>
}

function Sources({ workspace, options, anchors, run }: {
  workspace: EvidenceProps; options: Options; anchors: Anchor[]; run?: string
}) {
  const included = options.rows.filter(r => anchors.some(a => a.kind === 'element' && a.id === r.id))
  return <div className={block}>
    <h3 className="font-bold">依据索引 · {anchors.length}</h3>
    {anchors.map(a => {
      const unit = a.kind === 'evidence' && options.sources.find(s => s.id === a.id)
      const citation = a.kind === 'law' && options.citations.find(c => c.id === a.id)
      const fact = a.kind === 'fact' && workspace.data.records.find(r => r.id === a.id)?.prop
      const destination = a.kind === 'element' ? '证据材料库&view=要件矩阵&element=' + a.id :
        fact ? '证据材料库&view=事实账本&proposition=' + fact : citation ? '法律检索&citation=' + a.id : ''
      const verify = run ? async (signal: AbortSignal) => {
        const url = workspace.base + '/organization/arguments/runs/' + run + '/sources/' + encodeURIComponent(a.alias)
        const ref = await api<Anchor>(url, { signal, active: true })
        return a.alias === ref.alias && a.version === ref.version && ref.id === a.id && ref.kind === a.kind && ref.text === a.text
      } : undefined
      return <article key={a.alias} id={'source-' + a.alias} tabIndex={-1} className="grid min-w-0 gap-2 border-t border-line pt-3 focus:bg-paper">
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone="green">{a.alias} · {kinds[a.kind]}</Badge>
          {unit && included.some(r => r.support_ids.includes(a.id)) && <Badge tone="green">支持</Badge>}
          {unit && included.some(r => r.counter_ids.includes(a.id)) && <Badge tone="amber">反向</Badge>}
          <span className="text-xs text-muted" title={a.version}>版本 {a.version.length > 30 ? a.version.slice(0, 8) + '…' : a.version}</span>
        </div>
        {unit ? <EvidenceSources workspace={workspace} sources={[unit]} verify={verify} /> :
          <p className="max-h-44 overflow-auto whitespace-pre-wrap">{a.text}</p>}
        {citation && <p>{citation.title} · {citation.locator} · {citation.version}　<SourceLink url={citation.url} /></p>}
        {destination && <a className="text-teal underline" href={workspace.base + '?tab=' + destination}
          target="_blank" rel="noopener noreferrer">新窗口核对{a.kind === 'element' ? '要件矩阵' : fact ? '事实账本' : '法律引用'} ↗</a>}
        {((a.kind === 'evidence' && !unit) || (a.kind === 'law' && !citation)) &&
          <p className="text-rust">当前版本不可定位，请回矩阵复核。</p>}
      </article>
    })}
  </div>
}

function History({ options, actions }: { options: Options; actions: Actions }) {
  return <Section title="历史记录" sub="仅显示本任期最近的 20 份人工草稿和 20 次运行。两者均须独立复核。">
    <div className="grid min-w-0 gap-3">
      {!options.drafts.length && !options.runs.length && <Empty>暂无草稿或运行记录。</Empty>}
      {options.runs.map(r => <div key={r.id} className="flex flex-wrap items-center justify-between gap-2">
        <p><Badge>法律论证</Badge>　{r.issue} · 运行修订号 {r.revision} · {r.stale ? '需复核' : states[r.state] ?? r.state}</p>
        <Button disabled={actions.busy} onClick={() => actions.read(r.id)}>查看运行</Button>
      </div>)}
      {options.drafts.map(d => <details key={d.id} className="rounded-lg border border-line p-3">
        <summary>
          <Badge tone={d.stale ? 'amber' : 'neutral'}>{d.stale ? '人工草稿 · 需复核' : '人工草稿'}</Badge>
          <strong>　{d.issue}　</strong>{showDate(d.created_at)}
        </summary>
        <p className="mt-3 text-muted">我方为{d.side === 'claimant' ? '请求方' : '被请求方'} · 相对方 {d.opponent}</p>
          <p className="mt-2 whitespace-pre-wrap">{d.stale ? '原依据已变化，请重新核对。' : d.text}</p>
      </details>)}
    </div>
  </Section>
}

function Comparison({ data }: { data: NonNullable<Report['comparison']> }) {
  const ranks: Record<string, string> = { major: '重大', normal: '一般', minor: '较低' }
  return <section className={block} aria-label="补证前后对照">
    <h3 className="font-bold">补证前后对照</h3>
    <p>{data.sources.map(s => [s.change, s.before, s.after].filter(Boolean).join(' ')).join(' · ') || '关联依据没有增减或修订'}</p>
    {data.hidden && <Notice tone="amber">旧版材料或立场已有变化，已隐藏旧稿与风险详情。</Notice>}
    {data.rows.map(r => <div key={r.element} className="grid gap-2">
      <strong>{r.element} · 论点与质疑</strong>
      <div className="grid gap-2 sm:grid-cols-2">
        {(['before','after'] as const).map(k => <div key={k} className="grid content-start gap-2 rounded-lg bg-paper p-3">
          <b>{k === 'before' ? '上次' : '本次'}</b>
          <p>{r[k] || '暂无可展示意见'}</p>
          {(k === 'before' ? r.prior_risks : r.risks).map(p => <p key={p.key}>
            {p.key} · {ranks[p.risk]} · {p.impact}　{p.gap}</p>)}
        </div>)}
      </div>
      <p>仍需核对　{r.remaining || '请结合独立审查确认'}</p>
    </div>)}
    <small>编号只在各自版本内有效。质疑减少不代表缺口已经消除。</small>
  </section>
}

function Run({ report, options, workspace, actions, review }: {
  review: () => void
  report: Report; options: Options; workspace: Props; actions: Actions
}) {
  const [reason, setReason] = useState('')
  const [comparing, compare] = useState(false)
  if (comparing && report.strategy_available) return <StrategyPage {...{ workspace, report, review }} back={() => compare(false)}>
    <Sources workspace={workspace} options={options} anchors={report.sources} run={report.id} />
  </StrategyPage>
  return <Section title={report.issue} sub={'法律论证 · 运行修订号 ' + report.revision}
    action={<Button onClick={() => actions.read()} disabled={actions.busy}>返回论证准备</Button>}>
    <div className="mb-4 flex flex-wrap gap-2">
      {report.strategy_available && <Button tone="primary" onClick={() => compare(true)}>比较诉讼策略</Button>}
      {report.steps.map(s => <Badge key={s.phase} tone={s.state === 'SUCCEEDED' ? 'green' : 'neutral'}>
        {s.skill} · {phases[s.phase] ?? s.phase} · {states[s.state] ?? s.state}
      </Badge>)}
    </div>
    <div className="grid min-w-0 items-start gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(18rem,30%)]">
      <div className="grid min-w-0 gap-4">
        <p>我方为{report.side === 'claimant' ? '请求方' : '被请求方'} · 相对方 {report.opponent}</p>
        <p className="rounded-lg bg-paper p-3 text-muted">
          上限 ¥{report.costs.cap}　已结 ¥{report.costs.settled}　预占 ¥{report.costs.reserved}　其中待核 ¥{report.costs.pending}
          {Object.entries(report.costs.usage).map(([key, count]) =>
            <span key={key}>　{key === 'input_tokens' ? '输入令牌' : key === 'output_tokens' ? '输出令牌' : key} {count}</span>)}
        </p>
        <Notice tone={report.stale || !report.review_current ? 'amber' : 'green'}>
          {report.stale ? '依据已有变化，请回矩阵复核' : states[report.state] ?? report.state}
          {report.stop_reason && ' · ' + report.stop_reason}
          {!report.review_current && '。当前版本未完成独立审查，不能批准。'}
        </Notice>
        {report.steps.length > 1 && <p className="text-xs text-muted">
          三个角色分别读取获准材料，使用同一本机模型，可能出现相同遗漏。请回查原件并核对法源。
        </p>}
        {!!report.uncovered.length && <details>
          <summary>覆盖限制与待核事项 · {report.uncovered.length}</summary>
          {report.uncovered.map((s, i) => <p key={i}>{s}</p>)}
        </details>}
        {!report.stale && report.mode === 'limited' && <section className={block} aria-label="交锋覆盖情况">
          <h3 className="font-bold">有限交锋 · 已进入 {report.round} / 2 轮</h3>
          {report.steps.some(s => s.phase === 'followup' && s.state === 'SKIPPED') &&
            <p>未进入第二轮。无符合条件的新问题或时间不足，请核对覆盖限制。</p>}
          {report.steps.some(s => s.phase === 'rebuttal' && s.state === 'SKIPPED') &&
            report.steps.some(s => s.phase === 'followup' && s.state === 'SUCCEEDED') &&
            <p>追问未产生有效新问题，已停止交锋。</p>}
          <div className="grid gap-2 sm:grid-cols-2">
            {report.directions.map(d => <div key={d.name} className="grid rounded-lg bg-paper p-3">
              <strong>{d.name} · {d.status}</strong>
              <span>{d.questions.join('、') || '未见对应质疑'}</span>
              {!!d.remaining.length && <span className="text-amber-800">仍待答复或补证 · {d.remaining.join('、')}</span>}
            </div>)}
          </div>
          <p className="text-xs text-muted">检查状态来自首轮反方回执，问题按内容归类。未查方向须复核，独立审查另列。</p>
        </section>}
        {!report.stale && report.comparison && <Comparison data={report.comparison} />}
        {!report.stale && <Differences rows={report.differences} />}
        {!report.stale && report.practice && <Hearing key={report.id} data={report.practice} report={report} actions={actions} />}
        {!report.stale && <ArgumentReview report={report} actions={actions} />}
        {report.actions.some(a => controls[a]) && <details className={block}>
          <summary>运行控制</summary>
          <Field label="操作理由">
            <input className="field" maxLength={1000} value={reason} onChange={e => setReason(e.target.value)} />
          </Field>
          <div className="flex flex-wrap gap-2">
            {report.actions.filter(a => controls[a]).map(a =>
              <Button key={a} disabled={actions.busy || !reason.trim()} tone={a === 'cancel' ? 'danger' : 'plain'}
                onClick={() => actions.control(a, reason.trim())}>{controls[a]}</Button>)}
          </div>
        </details>}
      </div>
      <Sources workspace={workspace} options={options} anchors={report.sources} run={report.id} />
    </div>
  </Section>
}

type Review = Pick<Report, 'id' | 'row_ids' | 'side' | 'opponent' | 'mode'>
function Prepare({ workspace, options, actions, row, prior }: {
  prior?: Review
  workspace: Props; options: Options; actions: Actions; row: Row
}) {
  const { plan, busy, reset } = actions
  const [side, setSide] = useState(prior?.side ?? '')
  const [opponent, setOpponent] = useState(prior?.opponent ?? '')
  const [asOf, setAsOf] = useState(() => options.citations.find(c => row.citation_ids.includes(c.id))?.as_of ?? localDate(Date.now()).slice(0, 10))
  const [extra, setExtra] = useState<string[]>(prior?.row_ids.filter(id => id !== row.id) ?? [])
  const [parent, setParent] = useState(prior?.mode === 'standard' ? prior.id : '')
  const [limited, setLimited] = useState(false)
  const [verified, verify] = useState<string[]>([])
  const [reason, setReason] = useState('')
  const [text, setText] = useState('')
  const [cutoff, setCutoff] = useState('')
  const [expired, expire] = useState(false)
  const peers = options.rows.filter(r => r.id !== row.id && r.issue === row.issue && r.claim === row.claim && r.state === 'CONFIRMED')
  const selected = [row, ...peers.filter(r => extra.includes(r.id))]
  const previous = options.runs.filter(r => r.mode === (limited ? 'limited' : 'standard') &&
    ((r.stale && ['AWAITING_REVIEW', 'BLOCKED'].includes(r.state)) || ['APPROVED', 'RESERVED', 'STALE', 'CANCELLED', 'FAILED'].includes(r.state)) &&
    r.row_ids.length === selected.length && selected.every(item => r.row_ids.includes(item.id)))
  const eligible = options.sources.filter(s => selected.some(r => r.support_ids.includes(s.id) || r.counter_ids.includes(s.id)))
  const statements = options.standard ? eligible.filter(s => verified.includes(s.id)).map(s =>
    ({ unit_id: s.id, speaker: opponent.trim(), confirmed: true, quote: s.quote })) : []
  useEffect(() => {
    expire(false)
    if (!plan) return
    const timer = setTimeout(() => expire(true), Math.max(0, Date.parse(plan.expires_at) - Date.now()))
    return () => clearTimeout(timer)
  }, [plan])
  const inspect = () => {
    const now = cutoff || new Date().toISOString()
    setCutoff(now)
    actions.preflight({
      mode: limited ? 'limited' : 'standard', side, opponent: opponent.trim(), issue: row.issue,
      rows: selected.map(({ id, revision }) => ({ id, revision })),
      ...(selected.length > 1 && { group_reason: reason.trim() }),
      ...(previous.some(r => r.id === parent) && { parent_run_id: parent }),
      as_of: asOf, cutoff: now, route_id: options.route_id ?? 'manual',
      max_rounds: limited ? 2 : 1, amount_cap: '0.000000', excluded: [], actual_statements: statements,
    })
  }
  return <Section title={row.issue} sub={row.claim} action={<Badge tone="green">律师确认 · 第 {row.revision} 版</Badge>}>
    <div className="grid min-w-0 gap-4">
      {selected.map(r => <div className="grid gap-1 rounded-lg bg-paper p-3" key={r.id}>
        <strong>{r.element}</strong>
        <p>举证责任　{r.burden}</p>
        <p className="text-muted">已核事实 {r.fact_ids.length}　支持 {r.support_ids.length}　反向 {r.counter_ids.length}　法源 {r.citation_ids.length}</p>
        {r.gap && <p className="text-rust">证据缺口　{r.gap}</p>}
      </div>)}
      {!plan ? <form className="grid min-w-0 gap-4" onSubmit={e => {
        e.preventDefault()
        inspect()
      }} onChange={() => { setCutoff(''); reset() }}>
        {!!peers.length && <details>
          <summary className="text-teal">合并同一争点的其他要件 · 已选 {extra.length}</summary>
          {peers.map(r => <label className="mt-2 block" key={r.id}>
            <input type="checkbox" checked={extra.includes(r.id)}
              disabled={!extra.includes(r.id) && extra.length >= 19}
              onChange={e => { setParent(''); verify([]); setExtra(e.target.checked ? [...extra, r.id] : extra.filter(id => id !== r.id)) }} />
           　{r.element} · 第 {r.revision} 版
          </label>)}
          {!!extra.length && <Field label="合并理由">
            <input className="field" maxLength={1000} required value={reason} onChange={e => setReason(e.target.value)} />
          </Field>}
        </details>}
        <fieldset disabled={busy} className="grid min-w-0 gap-3 lg:grid-cols-3">
          <Field label="我方代理立场">
            <select className="field" required value={side} onChange={e => setSide(e.target.value)}>
              <option value="" disabled>请选择立场</option>
              <option value="claimant">请求方（如原告）</option>
              <option value="respondent">被请求方（如被告）</option>
            </select>
          </Field>
          <Field label="相对方">
            <input className="field" required maxLength={300} placeholder="填写本次论证对象" value={opponent} onChange={e => { setOpponent(e.target.value); verify([]) }} />
          </Field>
          <Field label="法律适用时点">
            <input className="field min-w-0" type="date" required value={asOf} onChange={e => setAsOf(e.target.value)} />
          </Field>
        </fieldset>
        {options.limited && <label className={block}>
          <span><input type="checkbox" checked={limited} disabled={busy}
            onChange={e => { setLimited(e.target.checked); setParent(''); reset() }} /> 启用有限交锋</span>
          <span className="text-sm text-muted">首轮回应出现新的重大疑点时再追问一次。最多两轮、7 次本机生成、20 分钟，包含独立审查。</span>
        </label>}
        {!!previous.length && <Field label="复查历史运行">
          <select className="field" value={parent} disabled={busy} onChange={e => setParent(e.target.value)}>
            <option value="">独立运行，不关联历史</option>
            {previous.map(r => <option key={r.id} value={r.id}>
              {showDate(r.created_at)} · {r.opponent} · {r.stale ? '需复核' : states[r.state] ?? r.state}
            </option>)}
          </select>
        </Field>}
        {options.standard && !!eligible.length && <details className={block}>
          <summary>核验对方实际陈述 · 已确认 {statements.length} 段</summary>
          <p className="my-2 text-muted">仅在原文整段确为相对方本人发言时勾选。回单或我方转述不能替代对方发言。</p>
          {eligible.map(s => <div key={s.id} className="mt-3 grid gap-2">
            <EvidenceSources workspace={workspace} sources={[s]} />
            <label className="font-medium"><input type="checkbox" checked={verified.includes(s.id)}
              disabled={busy || !opponent.trim() || s.quote.length > 4000}
              onChange={e => verify(e.target.checked ? [...verified, s.id] : verified.filter(id => id !== s.id))} />
             　已核对发言人，整段为{opponent.trim() || '相对方'}原话</label>
          </div>)}
        </details>}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-muted">以提交预检时为材料截止时间。预检不调用模型。</p>
          <Button type="submit" tone="primary" disabled={busy || !side || !opponent.trim() || !asOf || (!!extra.length && !reason.trim())}>核对论证范围</Button>
        </div>
      </form> : <>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p>我方为{side === 'claimant' ? '请求方' : '被请求方'} · 相对方 {opponent} · 法律适用时点 {asOf}<br />
            <span className="text-muted">材料截至 {showDate(cutoff)} · 费用上限 ¥{plan.quote}</span>
          </p>
          <Button disabled={busy} onClick={() => { reset(); setCutoff('') }}>调整范围</Button>
        </div>
        {expired && <Notice>预检已过期，请调整范围后重新预检。</Notice>}
        {!!plan.blockers.length && <Notice>{plan.blockers.join('。')}</Notice>}
        <Differences rows={plan.differences} />
        {plan.changes && <section className={block}>
          <strong>复查范围 · 仅本争点</strong>
          {plan.changes.map((s,i) => <p key={i}>{s.change}　{s.before || '—'} → {s.after || '—'}</p>)}
          {!plan.changes.length && <p>关联依据没有增减或修订</p>}
          <p>确认后创建关联版本，保留旧稿。其他争点不会重跑。</p>
        </section>}
        {!!plan.uncovered.length && <div className="rounded-lg border border-line p-3">
          <strong>覆盖限制与待核事项</strong>
          <ul className="mt-1 list-disc pl-5 text-muted">
            {plan.uncovered.map((s, i) => <li key={i}>{s}</li>)}
          </ul>
        </div>}
        <div className="grid min-w-0 items-start gap-4 xl:grid-cols-2">
          <div className={block}>
            <h3 className="font-bold">我方论证草稿</h3>
            <p className="text-muted">{statements.length ? '已核实对方原话 ' + statements.length + ' 段。' : '未纳入对方实际陈述。'}反方模拟和中立审查尚未执行，草稿不能作为已批准意见。</p>
            {plan.can_draft && <>
              <Field label="人工起稿">
                <textarea value={text} disabled={busy} maxLength={4000} rows={9} className="field"
                  placeholder="分列已核事实、材料记载、反向依据与证据缺口，写明结论成立的条件。"
                  onChange={e => setText(e.target.value)} />
              </Field>
              <Button tone="primary" disabled={busy || expired || !text.trim()} onClick={() => actions.draft(text.trim())}>保存人工草稿</Button>
            </>}
            {plan.steps.length > 1 && <p className="text-muted">三个角色共用同一本机模型，独立预读仍可能遗漏相同问题。</p>}
            {plan.steps.map((s, i) => <p key={i} className="text-muted">
              {phases[s.phase]} · 本机 · {s.model} · {s.version}<br />
              输入上限 {s.input_limit} 令牌，输出上限 {s.output_limit} 令牌，限时 {s.timeout} 秒。仅使用已列依据，不包含人工草稿。
            </p>)}
            {plan.can_start && <Button disabled={busy || expired} onClick={actions.start}>{plan.mode === 'limited' ? '确认本机有限交锋' : plan.steps.length > 1 ? '确认本机标准检查' : '确认本机 C18 起稿'}</Button>}
            <p className="text-xs text-muted">预检有效至 {showDate(plan.expires_at)}</p>
          </div>
          <Sources workspace={workspace} options={options} anchors={plan.sources} />
        </div>
      </>}
    </div>
  </Section>
}

export function PracticeRuns(workspace: EvidenceProps) {
  const actions = useArguments(workspace)
  const { view, busy, error, notice } = actions
  if (!view) return error
    ? <Notice tone="red">{error} <Button onClick={() => actions.read()}>重试</Button></Notice>
    : <p role="status">正在核对本案论证记录…</p>
  const { report, options } = view
  const runs = options.runs.filter(r => !r.stale)
  return <div className="grid min-w-0 gap-3">
    {notice && <div role="status"><Notice tone="green">{notice}</Notice></div>}
    {error && <div role="alert"><Notice tone="red">{error}</Notice></div>}
    {!report ? <>
      {!runs.length && <Notice>暂无有效运行。请先在「法律研究 → 法律论证」中完成本案争点分析。</Notice>}
      {runs.map(r => <div key={r.id} className="flex flex-wrap items-center justify-between gap-2">
        <p>{r.issue} · {showDate(r.created_at)} · {states[r.state] ?? r.state}</p>
        <Button disabled={busy} onClick={() => actions.read(r.id)}>查看演练范围</Button>
      </div>)}
    </> : <>
      <div><Button disabled={busy} onClick={() => actions.read()}>重选论证记录</Button></div>
      {report.stale ? <Notice>论证依据已变更，请先复核。</Notice> : !report.practice
        ? <Notice>本次运行未开放互动演练，请核对本案演练授权和运行状态。</Notice>
        : <>
          <Hearing key={report.id} expanded data={report.practice} report={report} actions={actions} />
          <Sources workspace={workspace} options={options} anchors={report.sources} run={report.id} />
        </>}
    </>}
  </div>
}

export default function Arguments(workspace: Props) {
  const actions = useArguments(workspace)
  const { view, busy, error, notice } = actions
  const [selected, select] = useState(workspace.initialRow)
  const [prior, setPrior] = useState<Review>()
  if (!view) return error ? <Notice tone="red">{error} <Button onClick={() => actions.read()}>重新载入</Button></Notice>
    : <p role="status">正在核对论证权限与材料范围…</p>
  const { report, options } = view
  const rows = options.rows.filter(r => r.state === 'CONFIRMED')
  const row = selected ? rows.find(r => r.id === selected) : rows[0]
  return <div className="grid min-w-0 gap-4 leading-6 [overflow-wrap:anywhere]">
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-line bg-white px-5 py-3">
      <div>
        <strong className="text-teal">{report?.mode === 'limited' ? '有限交锋　/　最多两轮与独立审查' : options.standard ? '标准检查　/　一轮交锋与独立审查' : '法律论证　/　我方起稿'}</strong>
        <p className="text-muted">{report ? '运行记录 · ' + showDate(report.created_at) : actions.plan ? '范围已预检 · 外发关闭' : options.route_id ? '本机模型 · ' + options.route_id : options.blockers.join('。') || '生成模型未就绪，可先人工起稿。'}</p>
      </div>
      <div className="flex flex-wrap gap-2">
        <Button disabled={busy} onClick={() => workspace.matrix(row?.id ?? '')}>返回要件矩阵</Button>
        <Button disabled={busy} onClick={() => actions.read(report?.id)}>刷新论证</Button>
      </div>
    </div>
    {notice && <div role="status"><Notice tone="green">{notice}</Notice></div>}
    {error && <div role="alert"><Notice tone="red">{error}</Notice></div>}
    {report ? <Run key={report.id} {...{ workspace, options, report, actions }} review={() => {
      const { id, row_ids, side, opponent, mode } = report
      setPrior({ id, row_ids, side, opponent, mode })
      select(row_ids[0])
      actions.reset()
      actions.read()
    }} /> :
      <div className="grid min-w-0 items-start gap-4 lg:grid-cols-[15rem_minmax(0,1fr)]">
        <Section title={'可选要件 · ' + rows.length} sub="每次核对一个争点">
          <div className="grid max-h-80 min-w-0 gap-2 overflow-auto lg:max-h-[60vh]">
            {rows.map(r => <button key={r.id} disabled={busy} aria-pressed={r.id === row?.id}
              className="grid min-w-0 gap-1 rounded-lg border border-line p-3 text-left hover:bg-paper aria-pressed:border-teal aria-pressed:bg-[#eef0ff]"
              onClick={() => { if (r.id !== row?.id) { actions.reset(); setPrior(undefined); select(r.id) } }}>
              <strong>{r.issue}</strong><span>{r.element}</span>
              <span className="text-xs text-muted">第 {r.revision} 版 · {r.gap ? '有证据缺口' : '已确认'}</span>
            </button>)}
            {!rows.length && <p className="text-muted">暂无可选要件。</p>}
          </div>
        </Section>
        {row ? <Prepare key={row.id} prior={prior?.row_ids.includes(row.id) ? prior : undefined} {...{ workspace, options, row, actions }} /> :
          <Notice>{rows.length ? '原要件已不可用，请重新选择。' : '请先在要件矩阵中核对依据并确认要件。'}</Notice>}
      </div>}
    <History options={options} actions={actions} />
  </div>
}
