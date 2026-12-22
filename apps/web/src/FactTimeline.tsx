import { useLayoutEffect, useRef, type ReactNode } from 'react'
import { Badge } from './ui'
import { type Row, link, stamp } from './organize'
import { markLabel } from './parsing'
import { allFacts, type EventRow, type Filters, type factIndex } from './factEvents'

type Display = {
  events: EventRow[]
  visible: EventRow[]
  selected?: Row
  choose: (id: string) => void
  filters: Filters
  update: (value: Filters) => void
  recorded: boolean
  clock: (value: boolean) => void
  timeline: boolean
  locate: (ref: string) => void
}

export const timelineMode = () => new URLSearchParams(location.search).get('mode') === 'timeline'

export function FactMode({ timeline }: { timeline: boolean }) {
  function switchMode(axis: boolean) {
    const url = new URL(location.href)
    url.searchParams.set('view', '事实账本')
    if (axis) url.searchParams.set('mode', 'timeline')
    else url.searchParams.delete('mode')
    history.replaceState(history.state, '', url)
    window.dispatchEvent(new Event('librarychange'))
  }
  return (
    <div
      role="group"
      aria-label="账本视图"
      className="inline-flex bg-paper rounded-lg border border-line p-1"
    >
      {['表格', '时间轴'].map((text, i) => (
        <button
          key={text}
          className={
            'inline-flex gap-2 items-center rounded-md px-3 py-1.5 text-sm font-semibold ' +
            (timeline === !!i ? 'bg-teal text-white' : 'text-muted hover:text-teal')
          }
          aria-pressed={timeline === !!i}
          onClick={() => switchMode(!!i)}
        >
          <svg
            aria-hidden="true"
            width="15"
            height="15"
            viewBox="0 0 16 16"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.4"
          >
            {i ? (
              <path d="M3 1V15M6 3H15M6 8H12M6 13H15M1 3H5M1 8H5M1 13H5" />
            ) : (
              <path d="M1 2H15V14H1ZM1 6H15M1 10H15M6 2V14" />
            )}
          </svg>
          {text}
        </button>
      ))}
    </div>
  )
}

function State({ state }: { state: string }) {
  const confirmed = state === '律师确认'
  const disputed = state === '存在争议'
  const inactive = state === '已驳回' || state === '无候选'
  return (
    <Badge tone={confirmed ? 'green' : disputed ? 'red' : inactive ? 'neutral' : 'amber'}>
      <span aria-hidden="true" className="mr-1">
        {confirmed ? '✓' : disputed ? '!' : inactive ? '–' : '◷'}
      </span>
      {state}
    </Badge>
  )
}

export function FactTimeline({
  events,
  visible,
  filters,
  update,
  selected,
  choose,
  recorded,
  clock,
  timeline,
  locate,
}: Display) {
  const container = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const box = container.current
    const active = box?.querySelector<HTMLElement>('button[aria-pressed=true]')
    if (!box || !active) return
    const top = active.getBoundingClientRect().top - box.getBoundingClientRect().top
    if (top < 36 || top + active.offsetHeight > box.clientHeight) box.scrollTop += top - 58
  }, [selected?.id, timeline, recorded, filters])
  const files = new Map<string, string>()
  for (const e of events)
    for (const { doc } of e.sources)
      if (doc) files.set(doc.id, doc.original_name + ' · ' + doc.receipt_no)
  const unique = (key: 'subject' | 'topic') =>
    Array.from(new Set(events.map((e) => e[key]).filter(Boolean))).sort()
  const field = (
    key: keyof Filters,
    name: string,
    all: string,
    choices: string[] | Map<string, string>,
  ) => (
    <label className="text-xs text-muted min-w-0">
      {name}
      <select
        aria-label={key === 'state' ? '筛选事实状态' : '筛选' + name}
        className="field !py-2 !text-sm"
        value={filters[key]}
        onChange={(e) => update({ ...filters, [key]: e.target.value })}
      >
        <option value="">{all}</option>
        {Array.isArray(choices)
          ? choices.map((v) => <option key={v}>{v}</option>)
          : Array.from(choices, ([id, value]) => (
              <option key={id} value={id}>
                {value}
              </option>
            ))}
      </select>
    </label>
  )
  const basis = recorded ? '材料记录时间' : '事件发生时间'
  const groups = [visible.filter((e) => e.time.key), visible.filter((e) => !e.time.key)]
  function summary(e: EventRow) {
    const active = selected === e.p
    return (
      <button
        aria-pressed={active}
        className="grid w-full text-left gap-1.5 [overflow-wrap:anywhere]"
        onClick={() => choose(e.p.id)}
      >
        <span className="flex items-center gap-1.5 flex-wrap">
          <State state={e.state} />
          {e.fact?.validity === '需复核' && <Badge tone="amber">需复核</Badge>}
          {!!e.issues && <Badge tone="amber">核查 {e.issues} 项</Badge>}
          <span className="text-xs text-muted">
            {e.subject || '主体待核'} · {e.topic}
          </span>
        </span>
        <strong className={active ? 'text-teal' : ''}>{e.p.question}</strong>
        {e.fact?.statement && <span className="line-clamp-2 text-muted">{e.fact.statement}</span>}
      </button>
    )
  }
  function sources(e: EventRow) {
    return e.sources.length ? (
      e.sources.map(({ use, doc, part }) => (
        <button
          key={use.id}
          className={link + ' text-xs text-left block py-1 [overflow-wrap:anywhere]'}
          onClick={() => {
            choose(e.p.id)
            locate(use.ref)
          }}
        >
          {doc?.original_name || use.source_type || '原文'}
          {part && ' · ' + markLabel(part)} ↗
        </button>
      ))
    ) : (
      <small className="text-muted">暂无可见依据</small>
    )
  }
  function group(rows: EventRow[], unknown: number): ReactNode {
    if (!rows.length) return null
    const title = unknown ? '日期不明' : basis
    return (
      <div key={title}>
        <div className="bg-paper text-muted px-3 py-2 text-xs font-semibold border-y border-line">
          {title} · {rows.length} 项
        </div>
        {timeline ? (
          <ol className="pl-3">
            {rows.map((e) => (
              <li key={e.p.id} className="relative border-l border-line pl-4 py-1">
                <span
                  aria-hidden="true"
                  className={
                    'absolute -left-1.5 top-5 size-3 rounded-full ring-4 ring-white border-2 border-teal ' +
                    (selected === e.p ? 'bg-teal' : 'bg-white')
                  }
                />
                <div
                  className={
                    'rounded-lg px-3 py-2.5 grid gap-1.5 ' +
                    (selected === e.p ? 'bg-[#eaf4f1]' : 'hover:bg-paper')
                  }
                >
                  <span className="text-teal font-semibold tabular-nums [overflow-wrap:anywhere]">
                    {e.time.label}
                  </span>
                  {summary(e)}
                  {sources(e)}
                </div>
              </li>
            ))}
          </ol>
        ) : (
          <table aria-label={title} className="table-fixed w-full min-w-[26rem] text-left">
            <thead className="text-muted text-xs">
              <tr>
                <th className="w-[26%] p-2">{basis}</th>
                <th>命题与核验状态</th>
                <th className="w-[25%] p-2">证据来源</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((e) => (
                <tr
                  key={e.p.id}
                  className={
                    'align-top border-t border-line ' +
                    (selected === e.p ? 'bg-[#eaf4f1]' : 'hover:bg-paper')
                  }
                >
                  <td className="p-2.5 tabular-nums [overflow-wrap:anywhere]">{e.time.label}</td>
                  <td className="py-2.5">{summary(e)}</td>
                  <td className="p-2">{sources(e)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    )
  }
  return (
    <div className="grid min-w-0 gap-3 text-sm">
      <div
        className={selected ? 'grid grid-cols-2 gap-2' : 'grid grid-cols-2 xl:grid-cols-4 gap-2'}
      >
        {field('subject', '主体', '全部主体', unique('subject'))}
        {field('topic', '事件类型（候选主题）', '全部类型', unique('topic'))}
        {field('source', '证据来源', '全部原件', files)}
        {field('state', '核验状态', '全部状态', [
          '候选',
          '待核实',
          '律师确认',
          '存在争议',
          '已驳回',
          '无候选',
        ])}
      </div>
      <div className="flex items-center gap-3 flex-wrap">
        <select
          aria-label="时间口径"
          className="field !mt-0 !w-auto !py-2 !text-sm"
          value={basis}
          onChange={(e) => clock(e.target.value === '材料记录时间')}
        >
          <option>事件发生时间</option>
          <option>材料记录时间</option>
        </select>
        <span role="status" className="text-muted">
          {visible.length} / {events.length} 项
        </span>
        <button className={link + ' ml-auto'} onClick={() => update(allFacts)}>
          重置筛选
        </button>
      </div>
      <div ref={container} className="overflow-auto max-h-[65vh] min-w-0">
        {groups.map(group)}
      </div>
    </div>
  )
}

export function Comparisons({
  rows,
  citation,
  locate,
}: {
  rows: Row[]
  citation: ReturnType<typeof factIndex>['citation']
  locate: (id: string) => void
}) {
  const issues = rows.filter((r) => r.kind === 'issue')
  return issues
    .filter((i) => i.current)
    .map((issue) => (
      <details key={issue.id} className="my-3 rounded-lg border border-line p-3">
        <summary className={link}>
          核查对照 · {issue.issue_type} · {issue.state}
        </summary>
        <p className="my-2">{issue.question}</p>
        <small>{[issue.subject, issue.event, issue.impact].filter(Boolean).join(' · ')}</small>
        <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,12rem),1fr))] gap-2 my-2">
          {rows
            .filter((r) => r.kind === 'use' && issue.uses.includes(r.id))
            .map((u) => {
              const { doc, part } = citation(u)
              return (
                <div
                  key={u.id}
                  className="bg-paper rounded-md p-3 text-sm grid content-start gap-2"
                >
                  <small>
                    {u.direction} · {u.speaker || '说话者未注明'} · {u.impact || u.state}
                  </small>
                  <blockquote className="whitespace-pre-wrap">“{u.quote}”</blockquote>
                  <span className="text-muted">用途 · {u.purpose}</span>
                  <button className={link + ' text-left'} onClick={() => locate(u.ref)}>
                    {doc?.original_name || u.source_type}
                    {part && ' · ' + markLabel(part)} ↗
                  </button>
                </div>
              )
            })}
        </div>
        {issues
          .filter((r) => r.chain === issue.chain)
          .map((r) => (
            <p key={r.id} className="text-sm mt-2">
              {r.prior_state || r.state}　{r.reason}　{r.scope}
              <small className="block text-muted">{stamp(r)}</small>
            </p>
          ))}
      </details>
    ))
}
