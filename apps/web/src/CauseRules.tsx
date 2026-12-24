import type { Matter } from './api'
import type { Context } from './case-api'
import { Field } from './Controls'
import { Section } from './ui'

export type Pack = {
  id: string
  version: number
  causes: string[]
  effective: string
  name: string
  relation: string
  issue: string
  element: string
  burden: string
  defense: string
  evidence: string
  skills: string
  tasks: string
}
export type Groups = Record<string, Record<string, string>>
export type Catalog = {
  causes: Groups
  templates: Record<string, string>
  packs?: Pack[]
  stamp?: string
}
type Impact = { elements: number; tasks: number; reports: number; strategies: number }
type Snapshot = {
  id: string
  case_type: string
  cause: string | null
  code: string | null
  actor: string
  at: string
  packs: Pack[]
  impact: Impact | null
  previous?: {case_type: string; cause: string | null} | null
}
export type Profiles = { history: Snapshot[]; impact: Impact }

export const fields = [
  ['relation', '法律关系', 200], ['issue', '争议焦点', 300], ['element', '法律要件', 300],
  ['burden', '证明责任核查', 300], ['defense', '常见抗辩', 250],
  ['evidence', '证据映射', 300], ['skills', '建议技能', 200], ['tasks', '必查任务', 300],
] as const

export function PackBody({ pack }: { pack: Pack }) {
  return (
    <dl className="mt-3 grid gap-2 text-sm leading-6 break-words">
      {fields.map(([key, title]) => <div key={key} className="grid grid-cols-[6rem_1fr]">
        <dt className="text-muted">{title}</dt>
        <dd className="min-w-0 whitespace-pre-wrap">{pack[key]}</dd>
      </div>)}
    </dl>
  )
}

function Packs({ list }: { list: Pack[] }) {
  if (!list.length) return <p className="text-sm text-muted">仅基础模板 · 暂无适用的已发布规则包</p>
  return <div className="grid gap-2">
    {list.map(p => <details key={p.id} className="rounded-lg border border-line bg-white px-3 py-2">
      <summary className="cursor-pointer text-sm font-bold break-words text-teal">
        {p.name} v{p.version}　<span className="font-normal text-muted">{p.effective} 生效</span>
      </summary>
      <PackBody pack={p} />
    </details>)}
    <p className="text-xs text-muted">仅覆盖所列核查项。技能和必查任务供律师选用，不自动运行、派单或计算金额。</p>
  </div>
}

function Counts({ value }: { value: Impact }) {
  return <p className="text-sm">本任期复核范围 · 要件 {value.elements} 项，补证任务 {value.tasks} 项，论证 {value.reports} 次，策略 {value.strategies} 版</p>
}

function selected(catalog: Catalog, code?: string | null) {
  return (catalog.packs ?? []).filter(p => code && p.causes.includes(code))
}

function Diff({ before, after }: {before: Pack[]; after: Pack[]}) {
  const prev = before.filter(p => !after.some(x => x.id === p.id && x.version === p.version))
  const next = after.filter(p => !before.some(x => x.id === p.id && x.version === p.version))
  if (!prev.length && !next.length) return null
  const join = (list: Pack[]) => list.map(p => p.name + ' v' + p.version).join('、')
  return <div className="rounded-lg bg-amber-50 p-3 text-sm leading-6 break-words text-amber-900">
    <b>匹配结果有变化</b>
    {prev.length > 0 && <p>移出或替换 · {join(prev)}</p>}
    {next.length > 0 && <p>新增或更新 · {join(next)}</p>}
    <p>原版仍保留。请在编辑案件信息中核对并确认换版。</p>
  </div>
}

export function RulePanel({ item, catalog }: {item: Matter; catalog: Catalog}) {
  if (!item.rules) return null
  const {history, impact} = item.rules
  const current = history[0]
  return <Section title="案由与适用规则" sub={catalog.templates[item.case_type] ?? '旧案类型 · 请核对'}>
    <div className="grid min-w-0 gap-3 break-words">
      <p>{current?.code ? item.cause + ' · 主办已确认' : '具体案由尚未确认，编辑案件信息后可确认'}</p>
      {current?.code && <Diff before={current.packs} after={selected(catalog, current.code)} />}
      <Packs list={current?.packs ?? []} />
      {current?.code && current.packs.length > 0 && current.packs.every(p=>p.causes.length>1) &&
        <p className="text-sm text-muted">当前规则包均覆盖多个案由，具体适用范围请逐包核对。</p>}
      <Counts value={impact} />
      {history.length > 0 && <details>
        <summary className="cursor-pointer font-semibold text-teal">适用历史 · {history.length} 次</summary>
        {history.map(h => <div key={h.id} className="mt-3 grid gap-2 border-t border-line pt-3 text-sm">
          <b>{h.actor}　{new Date(h.at).toLocaleString('zh-CN')}</b>
          {h.previous && <span>变更前 · {h.previous.case_type} / {h.previous.cause || '待确认'}</span>}
          <span>{h.case_type} / {h.cause || '待确认'} · {h.code ? '已确认' : '基础模板'}</span>
          {h.impact && <Counts value={h.impact} />}
          <Packs list={h.packs} />
        </div>)}
      </details>}
    </div>
  </Section>
}

export function CauseField({ctx, item, kind, owner, choice, setChoice}: {
  ctx: Context; item?: Matter; kind: string; owner: string
  choice: string; setChoice: (s:string)=>void
}) {
  const catalog = ctx.options.cause_catalog
  if (!catalog) return <Field label="具体案由">
    <input className="field" name="cause" defaultValue={item?.cause ?? ''} placeholder="待确认" maxLength={200} />
  </Field>
  const group = catalog.causes[kind] ?? {}
  const code = Object.keys(group).find(k => group[k] === choice)
  const proposed = selected(catalog,code)
  const current = item?.rules?.history[0]
  const changed = item && (choice !== (item.cause || '') || kind !== item.case_type)
  const own = owner === ctx.user.membership_id
  return <div className="grid min-w-0 gap-3">
    <Field label="具体案由">
      <select name="cause" className="field" value={choice} onChange={e=>setChoice(e.target.value)}>
        <option value="">待确认 · 暂不选择</option>
        {choice && !code && <option value={choice}>{choice}（原记录）</option>}
        {Object.entries(group).map(([key,name])=><option key={key} value={name}>{name}</option>)}
      </select>
    </Field>
    <div className="grid min-w-0 gap-2 rounded-xl bg-canvas p-4 text-sm leading-6">
      <b>基础模板 · {kind}</b>
      <p>{catalog.templates[kind] ?? '旧案类型，请核对适用范围'}</p>
      {!catalog.packs ? <p className="text-muted">当前库仅登记案由。升级至 v21 后可确认并匹配规则包。</p>
        : code ? <>
          <b>匹配预览 · {proposed.length} 个规则包</b>
          <Packs list={proposed} />
          {current?.code && <Diff before={current.packs} after={proposed} />}
          {own ? <label key={kind+choice+owner} className="flex items-start gap-2 font-bold text-teal">
            <input className="mt-1" type="checkbox" name="confirm_code" value={code} />
            {current?.code === code ? '已核对影响，采用当前发布版本' : '确认具体案由并应用匹配规则'}
          </label> : <p>由指定主办在建案后确认，暂存为候选。</p>}
          {own && <p className="text-xs text-muted">{current?.code===code ? '不勾选将保留原版本。' : '未确认时只保留基础模板。'}</p>}
        </> : <p>常用案由未覆盖或尚未确认时，仅使用基础模板。</p>}
      {item?.rules && (changed || code) && <>
        <Counts value={item.rules.impact} />
        <p className="text-rust">更换案由、类型或适用版本后，原要件须复核，相关论证与策略需重新核对。历史记录保留。</p>
      </>}
    </div>
  </div>
}
