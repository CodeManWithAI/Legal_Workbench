import { useRef, useState, type ReactNode } from 'react'
import { showDate } from './case-api'
import { Field } from './Controls'
import type { EvidenceProps } from './EvidenceSources'
import { Badge, Button, Notice, Section } from './ui'
import { StrategyEditor } from './StrategyEditor'
import { editable, labels, useStrategy, type Checks, type Draft, type Path, type Strategy } from './useStrategy'
import type { Report } from './useArguments'

const verbs: Record<string, string> = { create: '建立方案', modify: '修改方案', reassess: '复查后修订', select: '选定', flag: '关联补证', return: '退回', defer: '暂缓' }
const group = 'flex flex-wrap items-center gap-2'
const panel = 'grid min-w-0 gap-3 rounded-lg border border-line p-4'
type Version = Strategy['versions'][number]

function Compare({ draft, checks, version }: { draft: Draft; checks: Checks; version?: Version }) {
  const [index, choose] = useState(0)
  const { clients, paths } = draft
  const references = (list: string[]) => list.map(a => {
    const alias = version ? version.aliases[a] : a
    return alias ? <button key={a} type="button" className="mr-2 text-teal underline" onClick={() => {
      document.getElementById('source-' + alias)?.focus()
    }}>{alias}</button> : <span key={a}>{a} 已变化　</span>
  })
  const rows: [string, (p: Path) => ReactNode][] = [
    ['判断', p => <div className="grid gap-1">
      {version?.affected.includes(p.key) && <strong className="text-rust">需要复核</strong>}
      {checks[p.key].blocked.map(x => <span className="text-rust" key={x}>{x}</span>)}
      {!checks[p.key].blocked.length && !version?.affected.includes(p.key) && <span>按所列条件评估</span>}
    </div>],
    [labels.premise, p => p.premise],
    ['支持依据', p => p.support.length ? references(p.support) : '待补强'],
    ['反向依据', p => p.counter.length ? references(p.counter) : '未关联，仍须核查'],
    [labels.risks, p => p.risks],
    [labels.steps, p => p.steps], [labels.owner, p => p.owner],
    ['用时 / 费用', p => checks[p.key].time + ' / ' + checks[p.key].cost],
    [labels.estimate, p => p.estimate || '未知'], [labels.switch, p => p.switch], [labels.fallback, p => p.fallback],
  ]
  return <div className="grid min-w-0 gap-3">
    {clients.map(c => <p className="text-sm" key={c.name}><b>{c.name} · {c.confirmed ? '已确认' : '待确认'}</b>　{c.goal}　{c.limits}　{c.preference}</p>)}
    <div className={group + ' md:hidden'}>{paths.map((p, i) => <Button key={p.key} tone={i === index ? 'primary' : 'plain'} onClick={() => choose(i)}>{p.name}</Button>)}</div>
    <div className="min-w-0 overflow-auto rounded-lg border border-line">
      <table className="w-full table-fixed text-left text-sm" aria-label="策略逐项对照">
        <thead className="bg-paper"><tr><th className="w-24 p-3 md:w-32">比较项</th>
          {paths.map((p, i) => <th className={'p-3 text-teal ' + (i !== index ? 'hidden md:table-cell' : '')} key={p.key}>{p.name}</th>)}
        </tr></thead>
        <tbody>{rows.map(([title, render]) => <tr className="border-t border-line align-top" key={title}>
          <th className="p-3 font-medium text-muted">{title}</th>
          {paths.map((p, i) => <td className={'border-l border-line p-3 ' + (i !== index ? 'hidden md:table-cell' : '')} key={p.key}>{render(p)}</td>)}
        </tr>)}</tbody>
      </table>
    </div>
  </div>
}

type Props = { workspace: EvidenceProps; report: Report; back: () => void; review: () => void; children: ReactNode }

export function StrategyPage({ workspace, report, back, review, children }: Props) {
  const { data, busy, error, request } = useStrategy(workspace, report.id)
  const [draft, edit] = useState<Draft>()
  const [checks, preview] = useState<Checks>()
  const [reason, explain] = useState('')
  const [choice, select] = useState('')
  const [item, attach] = useState('')
  const [confirmed, confirm] = useState(false)
  const [message, notify] = useState('')
  const [reviewing, askReview] = useState(false)
  const top = useRef<HTMLDivElement>(null)
  const focus = () => window.requestAnimationFrame(() => top.current?.focus())
  const reset = (note = '') => {
    edit(undefined); preview(undefined); explain(''); confirm(false); select(''); attach(''); notify(note); focus()
  }
  const warning = error && <Notice tone="red">{error}</Notice>
  if (!data) return <Section title="策略比较" action={<Button onClick={back}>返回论证详情</Button>}>
    {warning || <p role="status">正在核对论证及主办任期…</p>}
    {error && <Button disabled={busy} onClick={() => request('', undefined, () => reset())}>重新载入策略</Button>}
  </Section>
  const [v] = data.versions
  const working = draft ?? v?.draft
  const selected = v?.draft.paths.find(p => p.key === choice)
  const returned = data.events.some(e => e.number === v?.number && e.action === 'return')
  const flagged = !!v?.current && !!v.affected.length
  const decide = (action: string) => request('/decisions', {
    action, version_id: v.id, reason: reason.trim(), ...(['select','flag'].includes(action) && { path: choice }),
    ...(action === 'flag' && { item_id: item }),
  }, () => reset('已记录主办决定 · ' + verbs[action]))
  const reasonField = <Field label={draft ? '版本说明' : '决定理由'}>
    <input className="field" maxLength={1000} value={reason} onChange={e => explain(e.target.value)} />
  </Field>
  return <Section title="策略比较" sub={report.issue} action={<Button disabled={busy} onClick={back}>返回论证详情</Button>}>
    <div className="grid min-w-0 gap-4" tabIndex={-1} ref={top}>
      <div className="sticky top-0 z-10 max-h-36 overflow-auto rounded-lg border border-line bg-paper p-3 text-sm">
        <Badge tone={data.risks.length ? 'amber' : 'green'}>{data.risks.length ? '保留争议' : '已批准'} · {v ? '策略第 ' + v.number + ' 版' : '尚未建版'}</Badge>
        <strong>　适用范围　{data.scope}</strong>
        {data.risks.map((r, i) => <p key={i} className="text-rust">未决风险　{r}</p>)}
        <p>策略影响　{data.effect}</p>
      </div>
      <details><summary>覆盖限制与原审查意见</summary>
        {data.uncovered.map((s, i) => <p key={i}>{s}</p>)}
        <Button onClick={back}>回看七项审查</Button>
      </details>
      {warning}{message && <Notice tone="green">{message}</Notice>}
      {v && !v.current && <Notice tone="amber">论证已更新，旧决定仅供回看。重新核对引用与风险后保存新版。失效引用不会自动带入。</Notice>}
      {!draft && <div className={group}>
        {!flagged && <Button tone="primary" disabled={busy} onClick={() => {
          reset(); edit(editable(v))
        }}>{!v ? '拟定策略' : v.current ? '修改方案' : '复核并修订'}</Button>}
        <Button disabled={busy} onClick={() => request('', undefined, () => reset('已核对最新版本'))}>刷新策略</Button>
        <button className="text-teal underline" onClick={() => document.getElementById('strategy-history')?.focus()}>查看决定记录</button>
      </div>}
      {draft && !checks && <StrategyEditor {...{ draft, busy }} change={edit} sources={report.sources}
        preview={() => request('/preview', { draft }, result => { preview(result); focus() })} />}
      {working && (!draft || checks) && <Compare key={draft ? 'draft' : v.id} draft={working} checks={checks ?? v.checks} version={draft ? undefined : v} />}
      {draft && <div className={panel}>
        {checks && <>
          {reasonField}
          <label><input type="checkbox" checked={confirmed} onChange={e => confirm(e.target.checked)} /> 已逐项核对事实前提、原件、限制及变化内容</label>
          <div className={group}>
            <Button tone="primary" disabled={!confirmed || !reason.trim() || busy} onClick={() => request('/versions',
              { draft, reason: reason.trim(), confirmed }, () => reset('策略版本已保存，请另行记录主办决定。'))}>保存策略版本</Button>
            <Button disabled={busy} onClick={() => { preview(undefined); confirm(false); focus() }}>继续编辑</Button>
          </div>
        </>}
        <div><Button disabled={busy} onClick={() => reset()}>取消编辑</Button></div>
      </div>}
      {!draft && v?.current && <div className={panel}>
        <h3 className="font-bold">主办决定</h3>
        {returned && <Notice>本版已退回，修改并保存新版本后才能选定。</Notice>}
        <Field label="办理路径"><select className="field" value={choice} onChange={e => select(e.target.value)}>
          <option value="">选择需要办理的路径</option>
          {v.draft.paths.map(p => <option value={p.key} key={p.key}>{p.name}</option>)}
        </select></Field>
        {reasonField}
        <div className={group}>
          <Button tone="primary" disabled={busy || returned || !reason.trim() || !selected || !!v.checks[choice]?.blocked.length || v.affected.includes(choice)} onClick={() => decide('select')}>选定方案</Button>
          <Button disabled={busy || !reason.trim()} onClick={() => decide('return')}>退回本版</Button>
          <Button disabled={busy || !reason.trim()} onClick={() => decide('defer')}>暂缓决定</Button>
        </div>
        <h3 className="mt-2 font-bold">补证与复核</h3>
        <p className="text-sm text-muted">已核收件仅供筛选。关联后提醒复核所选路径，补件仍须在要件矩阵核实纳入。</p>
        {data.items.length ? <Field label="已核收件"><select className="field" value={item} onChange={e => attach(e.target.value)}>
          <option value="">请选择关联收件</option>
          {data.items.map(i => <option key={i.id} value={i.id}>{i.new ? '新增 · ' : ''}{i.receipt} · {i.name}</option>)}
        </select></Field> : <p>暂无可关联的已核收件</p>}
        <div className={group}>
          <Button disabled={busy || !item || !choice || !reason.trim()} onClick={() => decide('flag')}>关联补证并标记复核</Button>
          {flagged && <Button disabled={busy} onClick={() => askReview(true)}>转入标准复查</Button>}
        </div>
        {reviewing && <Notice tone="amber">请先确认补件已在矩阵核实。下一步返回论证准备，仍需手动预检及独立决定。
          <Button onClick={review}>确认进入论证准备</Button><Button onClick={() => askReview(false)}>留在此页</Button>
        </Notice>}
      </div>}
      <div className={panel} id="strategy-history" tabIndex={-1}>
        <strong>决定记录 · {data.events.length}</strong>
        {data.events.map((e, i) => {
          const old = data.versions.find(x => x.number === e.number)!
          const p = old.draft.paths.find(x => x.key === e.path)
          const doc = data.items.find(x => x.id === e.item)
          return <div className="border-t border-line pt-2" key={i}>
            <b>第 {e.number} 版 · {verbs[e.action]}　{p?.name} {doc?.name}</b>
            <p>{e.reason}</p>
            <small className="text-muted" title={e.actor}>主办 · {showDate(e.at)}　{old !== v || !old.current || (e.path && old.affected.includes(e.path)) ? '仅供回看' : ''}</small>
          </div>
        })}
        {data.versions.slice(1).map(old => <details key={old.id}><summary>回看第 {old.number} 版</summary>
          <p>{old.limits.scope}　{old.limits.risks.join(' · ')}</p>
          <Compare draft={old.draft} checks={old.checks} version={old} />
        </details>)}
      </div>
      {children}
    </div>
  </Section>
}
