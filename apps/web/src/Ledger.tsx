import { lazy, Suspense, useEffect, useMemo, useState } from 'react'
import { allFacts, factIndex, filterEvents, localTime } from './factEvents'
import { Comparisons, FactMode, FactTimeline, timelineMode } from './FactTimeline'
import { Badge, Button, Notice, Section } from './ui'
import { type Props, type Row, type Part, link, stamp, card } from './organize'
import { Origins, Issues } from './Origins'
import { interpret } from './suggestions'
import { markLabel } from './parsing'

const BatchFacts = lazy(() => import('./BatchFacts').then(m => ({ default: m.BatchFacts })))
const CaseConflicts = lazy(() => import('./CaseConflicts'))

export type Sheet = Props & {
  p: Row
  rows: Row[]
  uses: Row[]
  refs: Part[]
  url: string
  ignored: string[]
  setIgnored: (ids: string[]) => void
}
export const values = (f: HTMLFormElement) =>
  Object.fromEntries(new FormData(f)) as Record<string, string>
export const options = (names: string[]) => names.map((n) => <option key={n}>{n}</option>)
export function Uses({
  sheet: s,
  selected = [],
  name = 'uses',
}: {
  sheet: Sheet
  selected?: string[]
  name?: string
}) {
  return (
    <fieldset className="grid gap-2">
      <legend className="font-semibold mb-2">关联依据</legend>
      {s.uses.map((u) => (
        <label key={u.id} className="flex items-start gap-2">
          <input
            className="mt-1"
            type="checkbox"
            name={name}
            value={u.id}
            defaultChecked={selected.includes(u.id)}
          />
          <span>
            {u.direction} · {u.quote}　<small>{u.state}</small>
          </span>
        </label>
      ))}
    </fieldset>
  )
}
export function Refs({ refs }: { refs: Part[] }) {
  return (
    <>
      {refs.map((r, n) => (
        <option key={r.id} value={r.id}>
          {n + 1} · {markLabel(r)} · {r.quote.slice(0, 50)}
        </option>
      ))}
    </>
  )
}
type EntryFormProps = {
  refs: Part[]
  data: Props['data']
  locate: Props['locate']
  basis?: string
  propositions?: Row[]
  busy: boolean
  save: (e: React.FormEvent<HTMLFormElement>, create: boolean) => Promise<boolean>
}

function BasisForm({ refs, data, locate, basis = '', propositions, busy, save }: EntryFormProps) {
  const [selected, select] = useState(basis)
  const [manual, edit] = useState(false)
  const [verified, verify] = useState(false)
  const create = !!propositions
  const part = refs.find((r) => r.id === selected)
  const hint = part && !manual ? interpret(part, data) : undefined
  const file = part && data.items.find((d) => d.id === part.item_id)
  const scope = data.records.find(
    (r) => r.kind === 'entry' && r.parts?.some((ref) => ref.id === selected),
  )
  const allows = (action: string) =>
    scope?.items.every((id) => data.items.find((d) => d.id === id)?.actions.includes(action))
  const lawyer = allows('verify_fact')
  const editor = allows('edit_split')
  function reset(id: string) {
    select(id)
    edit(false)
    verify(false)
  }

  return (
    <form
      className="grid gap-3 mt-3 min-w-0"
      onSubmit={async (e) => {
        if (await save(e, create)) reset('')
      }}
    >
      <label className="min-w-0">
        证据原文
        <select
          className="field"
          required
          name="ref"
          value={part?.id || ''}
          onChange={(e) => reset(e.target.value)}
        >
          <option value="">请选择已确认的原文</option>
          <Refs refs={refs} />
        </select>
      </label>
      {selected && !part && <Notice>原引用不可用，请重新选择有效条目。</Notice>}
      {part && (
        <div className="rounded-md bg-paper text-sm p-3 grid gap-2 break-words">
          <button type="button" className={link + ' text-left'} onClick={() => locate(part.id)}>
            {file?.original_name} · {markLabel(part)} ↗
          </button>
          <p className="max-h-40 overflow-y-auto whitespace-pre-wrap">{part.quote}</p>
          {hint && (
            <>
              <strong>本地建议 · {hint.label}</strong>
              <p>仅依据所选原文。请核对用途、方向和主体。承诺或转述不能确认已经履行。</p>
              {hint.recorded && (
                <small>记录时间原文　{hint.recorded}，请单独核对时区和精度。</small>
              )}
            </>
          )}
          <button
            type="button"
            className={link + ' text-left'}
            onClick={() => {
              edit(!manual)
              verify(false)
            }}
          >
            {manual ? '重新带入建议' : '忽略建议，手动填写'}
          </button>
        </div>
      )}
      <div className="grid gap-3 min-w-0" key={part?.id + String(manual)}>
        {create && (
          <label>
            待证问题
            <input
              className="field"
              name="question"
              defaultValue={hint?.question}
              required
              maxLength={500}
              placeholder="待证问题，例如是否实际还款"
            />
          </label>
        )}
        <label>
          拟证明事项
          <input
            defaultValue={hint?.purpose}
            className="field"
            required
            maxLength={500}
            name="purpose"
            placeholder="这一段能说明什么"
          />
        </label>
        <div className="grid md:grid-cols-2 gap-2">
          <label>
            用途
            <select name="direction" defaultValue={hint?.direction || '待核'} className="field">
              {options(['正向', '反向', '待核'])}
            </select>
          </label>
          <label>
            原始来源
            <select name="source_type" defaultValue="其他" className="field">
              {options(['当事人陈述', '证人陈述', '文书', '交易', '沟通', '裁判记载', '其他'])}
            </select>
          </label>
        </div>
        <input
          name="speaker"
          placeholder="说话者或原始记录人，未知留空"
          className="field"
          defaultValue={hint?.speaker}
        />
        {propositions && (
          <details>
            <summary className={link}>主体与事件时间</summary>
            <div className="mt-2 grid gap-2">
              <input
                name="subject"
                defaultValue={hint?.subject}
                placeholder="涉及主体，同名不自动归并"
                className="field"
              />
              <input
                name="event"
                defaultValue={hint?.event}
                placeholder="原始时间表述，例如上个月"
                className="field"
              />
              <input name="precision" placeholder="时间精度或不确定性" className="field" />
              <label>
                事件起始
                <input type="datetime-local" name="from_at" className="field" />
              </label>
              <label>
                事件截止
                <input type="datetime-local" name="to_at" className="field" />
              </label>
              <label>
                材料记录时间
                <input type="datetime-local" name="recorded" className="field" />
              </label>
              <select name="supersedes" className="field" aria-label="关联旧命题">
                <option value="">独立命题</option>
                {propositions.map((q) => (
                  <option key={q.id} value={q.id}>
                    接续 · {q.question}
                  </option>
                ))}
              </select>
            </div>
          </details>
        )}
      </div>
      {lawyer && (
        <label>
          <input
            type="checkbox"
            name="lawyer"
            checked={verified}
            onChange={(e) => verify(e.target.checked)}
          />{' '}
          已核对本条证据用途，按律师核验保存
        </label>
      )}
      {part && !editor && (
        <small>
          {lawyer ? '当前权限仅支持核验用途后保存。' : '当前没有对本条证据的编辑权限。'}
        </small>
      )}
      <Button
        tone="primary"
        type="submit"
        disabled={busy || !part || !(editor || (lawyer && verified))}
      >
        {create ? '保存命题' : '添加依据'}
      </Button>
    </form>
  )
}

export function Ledger(props: Props & {
  section: string; basis: string; targetFact?: string; openFacts: () => void; lost: () => void
}) {
  const { data, can, locate, send, busy, section } = props
  const [id, setId] = useState(props.targetFact || '')
  const [drawer, setDrawer] = useState(() =>
    !!props.targetFact && data.records.some(r => r.kind === 'proposition' && r.id === props.targetFact),
  )
  function choose(value: string) {
    setId(value)
    setDrawer(true)
  }
  const [generating, setGenerating] = useState(false)
  const [timeline, setTimeline] = useState(timelineMode)
  const [filters, update] = useState(allFacts)
  const [recorded, clock] = useState(false)
  useEffect(() => {
    const sync = () => setTimeline(timelineMode())
    window.addEventListener('librarychange', sync)
    window.addEventListener('popstate', sync)
    return () => {
      window.removeEventListener('librarychange', sync)
      window.removeEventListener('popstate', sync)
    }
  }, [])
  const ps = data.records.filter((r) => r.kind === 'proposition')
  const entries = data.records.filter((r) => r.kind === 'entry')
  const refs = entries
    .filter((r) => r.current && !r.impact && r.state === '已确认')
    .flatMap((r) => r.parts)
  const [initial, setInitial] = useState(props.basis)
  const [ignored, setIgnored] = useState<string[]>([])
  const facts = section === '事实账本'
  const [manualRef, setManualRef] = useState('')
  const selectedRef = refs.find((r) => r.id === manualRef)
  const writer = data.actions.includes('edit_split') || data.actions.includes('verify_fact')
  const form = { refs, data, locate, busy, save }
  const { events, citation } = useMemo(() => factIndex(data, recorded), [data, recorded])
  const linked = new Set(data.records.filter((r) => r.kind === 'use').map((r) => r.ref))
  const uncovered = refs.filter((r) => !linked.has(r.id)).length
  const filtered = useMemo(() => filterEvents(events, filters), [events, filters])
  const visible = facts ? filtered.map((e) => e.p) : ps
  const p = visible.find((r) => r.id === id) || visible[0]
  useEffect(() => {
    if (p) setId(p.id)
    else setDrawer(false)
  }, [p?.id])
  const rows = data.records.filter((r) => p && r.prop === p.id && !r.case_pair)
  const valid = new Set(refs.map((ref) => ref.id))
  const uses = rows.filter((r) => r.kind === 'use' && r.current && !r.impact && valid.has(r.ref))
  const url = p ? 'propositions/' + p.id : ''
  const sheet: Sheet = { ...props, p, rows, uses, refs, url, ignored, setIgnored }
  async function generate() {
    update(allFacts)
    setGenerating(true)
    try {
      const created = await send('facts/generate', {})
      if (created) {
        choose(created)
        setInitial('')
      }
    } finally {
      setGenerating(false)
    }
  }
  async function manual(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const f = e.currentTarget
    const saved = await send('facts/manual', values(f))
    if (saved) {
      choose(saved)
      update(allFacts)
      setManualRef('')
      f.reset()
      f.closest('details')?.removeAttribute('open')
    }
  }
  async function save(e: React.FormEvent<HTMLFormElement>, create: boolean) {
    e.preventDefault()
    const f = e.currentTarget,
      b = values(f)
    for (const k of ['from_at', 'to_at', 'recorded', 'supersedes'])
      if (!b[k]) delete b[k]
      else if (k !== 'supersedes') b[k] = new Date(b[k]).toISOString()
    const saved = await send(
      create ? 'propositions' : url + '/uses',
      { ...b, lawyer: !!b.lawyer },
      create ? undefined : p.revision,
    )
    if (saved) {
      if (create) {
        choose(saved)
        update(allFacts)
        setInitial('')
      }
      f.reset()
      f.closest('details')?.removeAttribute('open')
    }
    return !!saved
  }
  return (
    <div
      className={
        'grid grid-cols-1 items-start gap-4 [overflow-wrap:anywhere] ' +
        (facts
          ? drawer && p
            ? 'lg:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)]'
            : ''
          : 'lg:grid-cols-[minmax(16rem,1fr)_2fr]')
      }
    >
      {section === '冲突核查' && data.actions.includes('resolve_conflict') && data.conflict_facts && (
        <Suspense fallback={<p role="status">正在载入全案冲突核查…</p>}>
          <CaseConflicts key={data.conflict_facts.join('/')} {...props} />
        </Suspense>
      )}
      {facts && data.manager && !timeline && (
        <div className="col-span-full">
          <Section
            title="全案事实整理"
            sub="从已确认的证据条目生成待核候选。不会自动确认事实，也不会改写已有记录。"
          >
            <div className="flex items-center gap-3 flex-wrap">
              <Button disabled={busy || !uncovered} tone="primary" onClick={generate}>
                AI 一键生成事实账本
              </Button>
              <span className="text-sm">
                有效原文 {refs.length} 处 · 待整理 {uncovered} 处 · 待证命题 {ps.length} 个
              </span>
            </div>
            {generating ? (
              <p role="status">本地模型正在整理，可能需要几分钟，请留在当前页…</p>
            ) : (
              <p className="text-sm text-muted mt-2">
                {!refs.length
                  ? '请先在拆分与归并中确认生成证据条目。'
                  : !uncovered
                    ? '现有原文已关联命题，可继续审改或手动补充。'
                    : '本地处理，不外发。模型辅助归类，原文摘录与金额、日期提取使用规则。'}
              </p>
            )}
            <Suspense fallback={<p role="status">正在载入批量确认…</p>}>
              <BatchFacts key={data.version} {...props} />
            </Suspense>
            <details className="mt-3">
              <summary className={link}>＋ 手动新增事实</summary>
              <form className="grid gap-3 mt-3" onSubmit={manual}>
                <label>
                  依据原文
                  <select
                    required
                    name="ref"
                    className="field"
                    value={selectedRef?.id || ''}
                    onChange={(e) => setManualRef(e.target.value)}
                  >
                    <option value="" disabled>
                      选择正式证据的原文
                    </option>
                    <Refs refs={refs} />
                  </select>
                </label>
                {selectedRef && (
                  <div className="grid gap-2 bg-paper p-3 text-sm">
                    <button
                      className={link + ' text-left'}
                      type="button"
                      onClick={() => locate(selectedRef.id)}
                    >
                      回查所选原文 · {markLabel(selectedRef)} ↗
                    </button>
                    <p className="max-h-40 overflow-y-auto whitespace-pre-wrap break-words">
                      {selectedRef.quote}
                    </p>
                  </div>
                )}
                <input
                  className="field"
                  name="question"
                  placeholder="待证问题"
                  maxLength={500}
                  required
                />
                <textarea
                  className="field"
                  name="statement"
                  placeholder="手动填写事实表述"
                  maxLength={1000}
                  required
                />
                <div className="grid gap-2 md:grid-cols-3">
                  <input
                    className="field"
                    name="subject"
                    placeholder="涉及主体（选填）"
                    maxLength={100}
                  />
                  <input
                    className="field"
                    name="event"
                    placeholder="事件时间（选填）"
                    maxLength={300}
                  />
                  <input
                    className="field"
                    name="amount"
                    placeholder="金额，元（选填）"
                    inputMode="decimal"
                  />
                </div>
                <div>
                  <Button type="submit" disabled={busy || !selectedRef}>
                    保存新增事实
                  </Button>
                </div>
              </form>
            </details>
          </Section>
        </div>
      )}
      <Section title="待证命题" action={facts && <FactMode timeline={timeline} />}>
        {writer && facts && !timeline && (
          <details className="mb-4" open={!!initial || undefined}>
            <summary className={link}>＋ 新建命题</summary>
            <BasisForm {...form} basis={initial} propositions={ps} />
          </details>
        )}
        {facts ? (
          <FactTimeline
            {...{ events, filters, update, recorded, clock, timeline, choose, locate }}
            visible={filtered}
            selected={drawer ? p : undefined}
          />
        ) : (
          <div className="grid gap-2">
            {ps.map((q) => (
              <button
                key={q.id}
                className={
                  'rounded-lg border border-line px-3 py-3 text-left break-words ' +
                  (q === p ? 'bg-pine text-white' : 'hover:bg-paper')
                }
                onClick={() => choose(q.id)}
              >
                {q.question}
              </button>
            ))}
          </div>
        )}
      </Section>
      {!p && ps.length ? (
        <Notice>没有匹配的命题。请调整条件或重置筛选。</Notice>
      ) : !p ? (
        <Notice>
          请先从正式证据条目中选择原文，在事实账本建立命题。
          {!facts && (
            <button className={link} onClick={props.openFacts}>
              前往事实账本
            </button>
          )}
        </Notice>
      ) : (
        <div
          hidden={facts && !drawer}
          className={facts ? 'fact-drawer' : 'grid gap-4 min-w-0'}
          key={p.id}
        >
          {facts && (
            <div className="drawer-bar">
              <b>事实详情</b>
              <Button onClick={() => setDrawer(false)}>关闭详情</Button>
            </div>
          )}
          {p.impact && <Notice>{p.impact}，请先复核原条目。现有命题和历史决定保留。</Notice>}
          <Section
            title={p.question}
            sub={
              '主体 ' +
              (p.subject || '待核') +
              ' · 事件 ' +
              (p.event || '未知') +
              ' · 记录 ' +
              (localTime(p.recorded) || '未知')
            }
          >
            {(p.from_at || p.to_at) && (
              <p>
                发生范围　{localTime(p.from_at) || '未知'} 至 {localTime(p.to_at) || '未知'} ·{' '}
                {p.precision}
              </p>
            )}
            {facts && <Comparisons rows={rows} citation={citation} locate={locate} />}
            {p.origin?.method && p.origin.method !== 'MANUAL' && (
              <div className="mb-3">
                <Notice>
                  {p.origin.method === 'MINING' ? '主办送核' :
                    p.origin.method === 'BGE_M3' ? '本地 BGE-M3 辅助' : '本地规则'}
                  {p.origin.topic ? ' · ' + p.origin.topic : ''}。{p.origin.gap}。
                </Notice>
              </div>
            )}
            <div className="grid gap-3">
              {rows
                .filter((r) => r.kind === 'use' && r.current)
                .map((u) => (
                  <div className="border-l-2 border-teal pl-3 break-words" key={u.id}>
                    <Badge tone={u.direction === '反向' || u.impact ? 'amber' : 'neutral'}>
                      {u.direction} · {u.impact || u.state}
                    </Badge>
                    <p className="my-2">
                      {u.speaker || '未注明'}　“{u.quote}”
                    </p>
                    <span className="text-muted">
                      {u.source_type} · {u.purpose}　
                    </span>
                    <button className={link} onClick={() => locate(u.ref)}>
                      定位原文 ↗
                    </button>
                    {facts && valid.has(u.ref) && !u.impact && can(u.items, 'verify_fact') && (
                      <details className="mt-2">
                        <summary className={link}>核验或调整用途</summary>
                        <form
                          className="grid gap-2 mt-2"
                          onSubmit={(e) => {
                            e.preventDefault()
                            void send(
                              url + '/uses',
                              { ...values(e.currentTarget), ref: u.ref, prior: u.id, lawyer: true },
                              p.revision,
                            )
                          }}
                        >
                          <select className="field" name="direction" defaultValue={u.direction}>
                            {options(['正向', '反向', '待核'])}
                          </select>
                          <input
                            required
                            className="field"
                            name="purpose"
                            defaultValue={u.purpose}
                          />
                          <input required className="field" name="reason" placeholder="调整依据" />
                          <Button disabled={busy} type="submit">
                            核验用途
                          </Button>
                        </form>
                      </details>
                    )}
                  </div>
                ))}
              {facts && writer && (
                <details>
                  <summary className={link}>＋ 补充正反依据</summary>
                  <BasisForm {...form} />
                </details>
              )}
            </div>
          </Section>
          {facts ? (
            <Facts {...sheet} />
          ) : section === '来源分组' ? (
            <Origins {...sheet} />
          ) : (
            <Issues key={p.id} {...sheet} />
          )}
        </div>
      )}
    </div>
  )
}

function Facts(s: Sheet) {
  const { data, rows, uses, send, busy, can, p, url, locate } = s
  const records = rows.filter((r) => r.kind === 'fact')
  const active = records.find((r) => r.active)
  const chooseUses = (form: HTMLFormElement) => new FormData(form).getAll('uses')
  const editable = data.actions.includes('edit_split') || data.actions.includes('verify_fact')
  function detail(r: Row) {
    const proofs = rows.filter((u) => r.uses.includes(u.id))
    const current = r.current && r.validity !== '已被替代'
    const canReview = current && can(r.items, 'verify_fact')
    return (
      <article key={r.id} className={card}>
        <div className="flex gap-2 items-center flex-wrap">
          <Badge tone={r.premise ? 'green' : 'amber'}>{r.state}</Badge>
          <Badge>{r.validity}</Badge>
          {r.premise && <strong className="text-teal">工作前提</strong>}
          <small>
            {r.source === 'MINING' ? '证据挖掘送核' : r.source === 'BGE_M3'
              ? '本地模型辅助候选'
              : r.source === 'RULE'
                ? '规则候选'
                : r.source === 'FIXTURE'
                  ? '模拟 AI 候选 · 标注样例'
                  : r.source === 'LAWYER'
                    ? '律师决定'
                    : '人工录入'}{' '}
            · {stamp(r)}
          </small>
        </div>
        <strong>
          {r.statement} {r.amount && ' · ¥ ' + r.amount}
        </strong>
        <p>
          {r.reason} {r.scope} · 主体关联 {r.identity}
        </p>
        {r.impact && <Notice>{r.impact}，请核对新旧依据。</Notice>}
        {proofs.map((u) => (
          <button key={u.id} className={link + ' text-left'} onClick={() => locate(u.ref)}>
            {u.direction} · {u.quote} ↗
          </button>
        ))}
        {!rows.some((x) => x.kind === 'assessment' && x.fact === r.id) && (
          <span>支持情况 · 未评估</span>
        )}
        {rows
          .filter((x) => x.kind === 'assessment' && x.fact === r.id)
          .map((x) => (
            <div key={x.id}>
              支持情况 · {x.support}　{x.reason}　{x.gap}
              <br />
              <small>{stamp(x)}</small>
            </div>
          ))}
        {canReview && (
          <>
            <details>
              <summary className={link}>记录支持情况</summary>
              <form
                className="grid gap-2 mt-2"
                onSubmit={async (e) => {
                  e.preventDefault()
                  const f = e.currentTarget
                  if (await send('facts/' + r.id + '/assessments', values(f), r.revision)) f.reset()
                }}
              >
                <select className="field" name="support">
                  {options([
                    '未评估',
                    '有支持',
                    '部分支持',
                    '存在冲突',
                    '证据不足',
                    '有相反材料',
                    '不适用',
                  ])}
                </select>
                <input className="field" required name="reason" placeholder="评估依据" />
                <input className="field" name="gap" placeholder="仍缺少的材料" />
                <Button type="submit" disabled={busy}>
                  保存评估
                </Button>
              </form>
            </details>
            <details open={p.origin && r.state === '候选' ? true : undefined}>
              <summary className={link}>律师核验与修订</summary>
              <form
                className="grid gap-2 mt-2"
                onSubmit={(e) => {
                  e.preventDefault()
                  const f = e.currentTarget
                  const input = values(f)
                  const action = (e.nativeEvent as SubmitEvent).submitter?.getAttribute(
                    'data-decision',
                  )
                  if (action) input.decision = action
                  if (input.decision === '律师确认') {
                    const selected = uses.filter((u) => chooseUses(f).includes(u.id))
                    if (!selected.some((u) => u.direction === '正向')) {
                      window.alert('确认需要至少一条正向依据，请先核对用途。')
                      return
                    }
                    if (selected.some((u) => u.state !== '已核验') && !input.verify_uses) {
                      window.alert('请先核验用途，或勾选同时核验所选依据。')
                      return
                    }
                  }
                  const together = input.decision === '律师确认' && !!input.verify_uses
                  delete input.verify_uses
                  void send(
                    'facts/' + r.id + '/decisions',
                    {
                      ...input,
                      ...(together ? { verify_uses: true } : {}),
                      uses: chooseUses(f),
                      current: active?.id || '',
                    },
                    r.revision,
                  )
                }}
              >
                <label>
                  事实表述
                  <textarea
                    className="field"
                    maxLength={1000}
                    name="statement"
                    required
                    defaultValue={r.statement}
                  />
                </label>
                {p.origin && data.manager && uses.some((u) => u.state !== '已核验') && (
                  <label>
                    <input type="checkbox" name="verify_uses" />{' '}
                    我已核对原文、用途和方向，确认事实时同时核验所选依据
                  </label>
                )}
                <input
                  name="amount"
                  className="field"
                  defaultValue={r.amount}
                  placeholder="金额，元"
                />
                <Uses sheet={s} selected={r.uses} />
                <label>
                  主体关联
                  <select className="field" name="identity" defaultValue={r.identity}>
                    {options(['候选', '已确认', '已驳回'])}
                  </select>
                </label>
                {(!p.origin || !data.manager || ['已驳回', '存在争议'].includes(r.state)) && (
                  <label>
                    账本决定
                    <select className="field" name="decision">
                      {options(
                        ['已驳回', '存在争议'].includes(r.state)
                          ? ['待核实']
                          : ['待核实', '律师确认', '存在争议', '已驳回'],
                      )}
                    </select>
                  </label>
                )}
                <input required className="field" name="reason" placeholder="决定理由" />
                <input className="field" required name="scope" placeholder="适用范围" />
                {p.origin && data.manager && !['已驳回', '存在争议'].includes(r.state) ? (
                  <div className="flex flex-wrap gap-2">
                    {['待核实', '律师确认', '存在争议', '已驳回'].map((v, i) => (
                      <button
                        type="submit"
                        disabled={busy}
                        data-decision={v}
                        key={v}
                        className={
                          'rounded-lg border border-line px-4 py-2 font-semibold ' +
                          (i === 1 ? 'bg-teal text-white' : i === 3 ? 'text-rust' : 'bg-white')
                        }
                      >
                        {['保存修改，待核实', '确认事实', '标记争议', '驳回事实'][i]}
                      </button>
                    ))}
                  </div>
                ) : (
                  <Button type="submit" tone="primary" disabled={busy}>
                    保存律师决定
                  </Button>
                )}
              </form>
            </details>
          </>
        )}
      </article>
    )
  }
  return (
    <Section title="事实版本" sub="律师确认仅供工作底稿使用，支持评估单独记录。">
      {editable && (
        <details className="mb-4">
          <summary className={link}>＋ 录入事实候选</summary>
          <form
            className="grid gap-3 mt-3"
            onSubmit={async (e) => {
              e.preventDefault()
              const f = e.currentTarget
              if (
                await send(
                  url + '/facts',
                  { ...values(f), uses: chooseUses(f), lawyer: can(p.items, 'verify_fact') },
                  p.revision,
                )
              ) {
                f.reset()
                f.closest('details')?.removeAttribute('open')
              }
            }}
          >
            <textarea required name="statement" className="field" placeholder="事实表述" />
            <input name="amount" className="field" placeholder="金额，元" />
            <Uses sheet={s} selected={uses.map((u) => u.id)} />
            <select className="field" name="source">
              <option value="MANUAL">人工录入</option>
              <option value="FIXTURE">标注样例 · 模拟 AI 候选</option>
            </select>
            <Button disabled={busy} type="submit">
              保存候选
            </Button>
          </form>
        </details>
      )}
      <div className="grid gap-3">
        {records.filter((r) => r.current && r.validity !== '已被替代').map(detail)}
        {records.length > 0 && (
          <details>
            <summary className={link}>事实修订历史</summary>
            {records.filter((r) => !r.current || r.validity === '已被替代').map(detail)}
          </details>
        )}
      </div>
    </Section>
  )
}
