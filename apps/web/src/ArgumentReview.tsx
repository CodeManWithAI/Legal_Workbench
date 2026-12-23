import { useState } from 'react'
import { Field } from './Controls'
import { Badge, Button, Empty, Notice } from './ui'
import type { Actions, Issue, Part, Report } from './useArguments'

export const phases: Record<string, string> = {
  followup: '第二轮追问', rebuttal: '第二轮回应', draft: '我方起稿', preread: '独立预读', challenge: '模拟质疑', response: '逐项回应', review: '中立审查',
}
const dimensions: Record<string, string> = {
  completeness: '事实完整性', accuracy: '表述准确性', sufficiency: '证据充分性', adverse: '反向风险',
  law: '法律适用', burden: '举证责任', consistency: '论证一致性',
}
const verdicts = { pass: '通过', issue: '发现问题', insufficient: '资料不足', not_run: '未执行' }
const routes: Record<string, string> = {
  supplement: '补证', verify_fact: '事实核实', verify_law: '法律依据复核', revise: '论证修订',
}
const decisions: Record<string, string> = { approve: '无保留批准', reserve: '保留争议底稿', return: '退回修订' }
const choices: Record<string, string> = {
  accept: '采纳', reject: '驳回', defer: '暂缓', return: '退回', resolve: '已解决', reserve: '保留争议', reopen: '重新核查',
}
const replies: Record<string, string> = { support: '补强', narrow: '缩小主张', gap: '承认缺口', unable: '暂不能回应' }
const card = 'grid min-w-0 content-start gap-2 rounded-lg border border-line p-3'
const tab = 'min-h-10 flex-1 border-b-2 border-transparent px-2 font-bold text-muted aria-pressed:border-teal aria-pressed:text-teal'
type Props = { report: Report; actions: Actions; locatePart?: (id: string) => void }

function References({ refs }: { refs: string[] }) {
  return <div className="flex flex-wrap gap-2">
    {refs.map(id => <button key={id} className="rounded bg-paper px-2 font-medium text-teal underline"
      onClick={() => document.getElementById('source-' + id)?.focus()}>{id}</button>)}
  </div>
}

function Basis({ report, selected }: { report: Report; selected: string[] }) {
  return <fieldset className="grid min-w-0 gap-1">
    <legend className="font-medium">本次依据</legend>
    {report.sources.filter(s => s.kind !== 'element').map(s => <label key={s.alias} className="flex items-start gap-2">
      <input type="checkbox" className="mt-1" name="source" value={s.alias} defaultChecked={selected.includes(s.alias)} />
      <span>{s.alias}　{s.text.slice(0, 90)}{s.text.length > 90 && '…'}</span>
    </label>)}
  </fieldset>
}

function Statement({ p, report, actions }: Props & { p: Part }) {
  const challenge = p.kind === 'challenge'
  const edit = report.can_revise && ['claim', 'response'].includes(p.kind)
  const label = p.round === 2 ? (challenge ? 'C19 · 第二轮模拟追问' : 'C18 · 第二轮回应') : challenge ? 'C19 · 模拟质疑' : p.kind === 'precheck' ? 'C20 · 独立预读' :
    (p.author === 'C18' ? 'C18' : '人工修订') + (p.kind === 'claim' ? ' · 我方主张' : ' · 我方回应')
  return <article id={'part-' + p.id} tabIndex={-1} className={card + ' focus:ring-2 focus:ring-teal ' + (challenge ? 'bg-[#fff9ee]' : 'bg-white')}>
    <div className="flex flex-wrap items-center gap-2">
      <strong>{label}</strong><span className="text-muted">{p.key} · v{p.revision}</span>
      {p.risk && <Badge tone={p.risk === 'major' ? 'red' : 'amber'}>{p.risk === 'major' ? '重大风险' : p.risk === 'normal' ? '一般风险' : '轻微风险'}</Badge>}
      {p.choice && <Badge>{replies[p.choice]}</Badge>}
    </div>
    <p className="whitespace-pre-wrap">{p.text}</p>
    {p.burden && <p>举证责任　{p.burden}</p>}
    {p.alternative && <p>替代解释　{p.alternative}</p>}
    {p.condition && <p>结论条件　{p.condition}</p>}
    {p.gap && <p className="text-rust">待核缺口　{p.gap}</p>}
    {p.impact && <p>影响　{p.impact}</p>}
    <References refs={p.refs} />
    {edit && <details>
      <summary className="font-medium text-teal">{p.kind === 'claim' ? '修订主张' : '修订回应'}</summary>
      <form className="mt-2 grid gap-3" onSubmit={e => {
        e.preventDefault()
        const data = new FormData(e.currentTarget)
        actions.save('parts/' + p.id + '/revisions', {
          prior_revision: p.revision, text: data.get('text'), reason: data.get('reason'),
          source_aliases: data.getAll('source'),
        }, '已保存人工修订，原审查仅供回看。请重新预检。')
      }}>
        <Field label="修订内容"><textarea name="text" defaultValue={p.text} className="field" required rows={4} maxLength={4000} /></Field>
        <Basis report={report} selected={p.refs} />
        <Field label="修订理由"><input className="field" name="reason" required maxLength={1000} /></Field>
        <Notice>修订会使这次审查变为历史记录。新版须另行审查。</Notice>
        <Button type="submit" disabled={actions.busy}>保存修订</Button>
      </form>
    </details>}
  </article>
}

function Debate({ report, actions }: Props) {
  const claims = report.parts.filter(p => p.kind === 'claim')
  return <>
    <section className={card}>
      <h3 className="font-bold">对方实际陈述 · 主办核实</h3>
      {report.actual_statements.map(s => <div key={s.alias}>
        <blockquote>{s.speaker}　“{s.quote}”</blockquote><References refs={[s.alias]} />
      </div>)}
      {!report.actual_statements.length && <p className="text-muted">当前范围未见经核实的对方陈述。</p>}
    </section>
    {!claims.length && <Empty>尚未收到有效的我方稿。</Empty>}
    {claims.map(p => {
      const objections = report.parts.filter(c => c.kind === 'challenge' && c.target === p.key)
      return <div className="grid min-w-0 gap-3" key={p.id}>
        <Statement {...{ p, report, actions }} />
        {objections.map(c => {
          const reply = report.parts.find(r => r.kind === 'response' && r.target === c.key)
          return <div key={c.id} className="grid min-w-0 gap-2 lg:grid-cols-2">
            <Statement p={c} {...{ report, actions }} />
            {reply ? <Statement p={reply} {...{ report, actions }} /> : <Notice>尚未收到对应回应。</Notice>}
          </div>
        })}
        {!objections.length && <p className="text-muted">当前没有对应的模拟质疑。请核对反方步骤和未覆盖范围。</p>}
      </div>
    })}
    {!!report.history.length && <details className={card}>
      <summary>历史意见 · {report.history.length}</summary>
      {report.history.map(p => <p key={p.id}>{p.key} · v{p.revision}　{p.text}</p>)}
    </details>}
  </>
}

function Review({ report, actions }: Props) {
  const done = report.checks.filter(c => c.status !== 'not_run').length
  const sections = [...report.preread, ...report.parts]
  return <>
    <strong>七项审查 · 已查 {done} / 7</strong>
    {!!report.review_set && !report.review_current && <Notice>以下为旧版审查，不能用于当前版本。</Notice>}
    {report.preread.map(p => <Statement key={p.id} {...{ p, report, actions }} />)}
    {report.checks.map(c => <details key={c.dimension} className={card}>
      <summary>
        <strong>{dimensions[c.dimension]}　</strong>
        <Badge tone={c.status === 'pass' ? 'green' : c.status === 'issue' ? 'red' : 'amber'}>{verdicts[c.status]}</Badge>
      </summary>
      <div className="mt-3 grid gap-2">
        <p>{c.text}　{c.reason}</p>
        {c.impact && <p>影响　{c.impact}</p>}
        {c.repair && <p>建议{routes[c.route]}　{c.repair}</p>}
        {c.parts.map(k => <p key={k} className="border-l-2 border-teal pl-2 text-muted">
          {k}　{report.review_current ? sections.find(p => p.key === k)?.text : '旧版段落，详见历史意见'}
        </p>)}
        <References refs={c.refs} />
      </div>
    </details>)}
  </>
}

function Transfer({ issue, report, actions, locatePart }: Props & { issue: Issue }) {
  const [kind, choose] = useState(issue.route in routes ? issue.route : 'supplement')
  const [key] = useState(() => crypto.randomUUID())
  const [preview, show] = useState<Record<string, unknown>>()
  const available = report.targets.filter(t => t.kind === kind)
  const owners = report.people.filter(p => p.can_receive)
  const assign = kind === 'supplement'
  return <details>
    <summary className="font-medium text-teal">转办问题</summary>
    {preview ? <div className="mt-3 grid gap-2">
      <strong>确认转办 · {routes[kind]}</strong>
      <p>目标　{available.find(t => t.target_id === preview.target_id)?.label}</p>
      {kind === 'revise'
        ? <button className="text-left text-teal underline" onClick={() => locatePart?.(String(preview.target_id))}>定位原段落</button>
        : <References refs={report.sources.filter(s => s.id === preview.target_id).map(s => s.alias)} />}
      {assign ? <Notice>接收人 {owners.find(p => p.owner_id === preview.owner_id)?.display_name} 将看到任务说明“{String(preview.title)}”。不随任务授予上传权限或分享论证稿。</Notice>
        : <p>仅记录本案待复核事项。后续仍须在对应位置核查。</p>}
      <p>办理理由　{String(preview.reason)}</p>
      <div className="flex flex-wrap gap-2">
        <Button disabled={actions.busy} onClick={() => show(undefined)}>返回修改</Button>
        <Button disabled={actions.busy} tone="primary" onClick={() => actions.save(
          'issues/' + issue.id + '/actions', preview, assign ? '已派发补证，待核对处理结果。' : '已记录转办，待主办复核。'
        )}>确认转办</Button>
      </div>
    </div> : <form className="mt-2 grid min-w-0 gap-3" onSubmit={e => {
      e.preventDefault()
      const data = Object.fromEntries(new FormData(e.currentTarget))
      const target = available.find(t => t.target_id === data.target_id)
      if (!target) return
      show({ ...data, kind, action_key: key, target_revision: target.target_revision,
        ...(assign && { matrix_version: report.matrix_version }) })
    }}>
      <Field label="转办类别">
        <select className="field" value={kind} onChange={e => choose(e.target.value)}>
          {Object.entries(routes).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
      </Field>
      {available.length ? <Field label="转办目标">
        <select className="field" key={kind} name="target_id" required>
          {available.map(t => <option key={t.target_id} value={t.target_id}>{t.label}</option>)}
        </select>
      </Field> : <Notice>当前范围没有相应目标。</Notice>}
      {assign && <>
        <Field label="任务负责人">
          <select name="owner_id" required className="field" defaultValue="">
            <option value="" disabled>选择接收人</option>
            {owners.map(p => <option key={p.owner_id} value={p.owner_id}>{p.display_name}</option>)}
          </select>
        </Field>
        <Field label="补证说明"><input name="title" className="field" required maxLength={300} /></Field>
      </>}
      <Field label="转办理由"><input className="field" name="reason" required maxLength={1000} /></Field>
      <Button type="submit" disabled={actions.busy || !available.length}>预览转办</Button>
    </form>}
  </details>
}

function Issues({ report, actions, locatePart }: Props) {
  return <>
    {report.issues.map(issue => <section className={card} key={issue.id}>
      <h3 className="font-bold">
        <Badge tone={issue.severity === 'major' ? 'red' : 'amber'}>{issue.severity === 'major' ? '重大风险' : '待核事项'}</Badge>
        　{choices[issue.state] ?? '待处理'} · {issue.reason}
      </h3>
      <p>{issue.scope}　{issue.repair}</p>
      <References refs={issue.refs} />
      {report.transfers.filter(t => t.issue_id === issue.id).map(t => <div className="grid gap-2" key={t.id}>
        <p>已转办 · {routes[t.kind]}　{t.task_id ? '任务编号 ' + t.task_id : '待复核'}</p>
        {t.kind === 'revise'
          ? <button className="text-left text-teal underline" onClick={() => locatePart?.(t.target_id)}>定位原段落</button>
          : <References refs={report.sources.filter(s => s.id === t.target_id).map(s => s.alias)} />}
      </div>)}
      {report.review_current && report.can_decide && <>
        <Transfer {...{ report, actions, issue, locatePart }} />
        <details>
          <summary className="font-medium text-teal">处理单项意见</summary>
          <form className="mt-2 grid min-w-0 gap-3" onSubmit={e => {
            e.preventDefault()
            const d = new FormData(e.currentTarget)
            actions.save('issues/' + issue.id + '/dispositions', {
              choice: d.get('choice'), scope: d.get('scope'), reason: d.get('reason'),
              prior_revision: issue.revision, source_aliases: d.getAll('source'),
            }, '已记录单项处置。')
          }}>
            <Field label="单项处置">
              <select className="field" name="choice" required defaultValue="">
                <option value="" disabled>选择处置</option>
                {Object.entries(choices).filter(([k]) => k !== 'reopen' || issue.state !== 'open').map(([k, v]) =>
                  <option key={k} value={k}>{v}</option>)}
              </select>
            </Field>
            <Field label="处置范围"><input className="field" name="scope" required maxLength={1000} /></Field>
            <Field label="处置理由"><input className="field" name="reason" required maxLength={1000} /></Field>
            <Basis report={report} selected={issue.refs} />
            <Button type="submit" disabled={actions.busy}>记录单项处置</Button>
          </form>
        </details>
      </>}
    </section>)}
    {!!report.blockers.length && <Notice>{report.blockers.join('。')}</Notice>}
    {report.decision && <div className={card}>
      <strong>{decisions[report.decision.choice]}</strong>
      <p>{report.decision.scope} · {report.decision.reason}</p>
      <p>剩余风险　{report.decision.residual_risks.join('、') || '未列出'}</p>
      <p>策略影响　{report.decision.strategy_effect}</p>
    </div>}
    {report.can_decide && <form className={card} onSubmit={e => {
      e.preventDefault()
      const d = Object.fromEntries(new FormData(e.currentTarget))
      const residual_risks = String(d.residual_risks).split('\n').map(s => s.trim()).filter(Boolean)
      actions.save('decisions', { ...d, residual_risks, review_set: report.review_set, content_digest: report.content_digest }, '已记录主办决定。')
    }}>
      <h3 className="font-bold">整份底稿 · 运行修订号 {report.revision}</h3>
      <Field label="底稿决定">
        <select name="choice" className="field" required defaultValue="">
          <option value="" disabled>选择决定</option>
          <option value="approve" disabled={!report.can_approve}>无保留批准</option>
          <option value="reserve" disabled={!report.can_reserve}>保留争议底稿</option>
          <option value="return">退回修订</option>
        </select>
      </Field>
      <Field label="适用范围"><input className="field" name="scope" required maxLength={1000} /></Field>
      <Field label="决定理由"><input className="field" name="reason" required maxLength={1000} /></Field>
      <Field label="剩余风险及条件"><textarea className="field" name="residual_risks" placeholder="每行一项。保留争议时必填。" maxLength={1000} /></Field>
      <Field label="策略影响"><textarea className="field" name="strategy_effect" required maxLength={1000} /></Field>
      <Button tone="primary" type="submit" disabled={actions.busy}>记录主办决定</Button>
    </form>}
    {!report.issues.length && !report.can_decide && !report.decision && <Empty>当前没有可处理的审查结果。</Empty>}
  </>
}

export function ArgumentReview(props: Props) {
  const [page, setPage] = useState<number>(() =>
    [1, 2].includes(history.state?.argumentPage) ? history.state.argumentPage : 0)
  function select(next: number) {
    history.replaceState({ ...history.state, argumentPage: next }, '')
    setPage(next)
  }
  function locatePart(id: string) {
    select(0)
    requestAnimationFrame(() => document.getElementById('part-' + id)?.focus())
  }
  return <>
    <div className="flex min-w-0 rounded-lg bg-paper">
      {['正反对照', '中立审查', '主办决定'].map((label, i) =>
        <button key={i} className={tab} aria-pressed={i === page} onClick={() => select(i)}>{label}</button>)}
    </div>
    <div key={props.report.revision} className="grid min-w-0 gap-3">
      {page === 0 ? <Debate {...props} /> : page === 1 ? <Review {...props} /> : <Issues {...props} locatePart={locatePart} />}
    </div>
  </>
}
