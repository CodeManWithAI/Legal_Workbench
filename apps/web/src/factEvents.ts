import type { Data, Row } from './organize'

export const allFacts = { subject: '', topic: '', source: '', state: '' }
export type Filters = typeof allFacts

// 只解析完整的日历表述。相对日期、模糊限定及不合法日期不参与排序。
function calendarKey(text: string) {
  const m = /^(\d{4})(?:年(?:(\d{1,2})月(?:(\d{1,2})日?)?)?|[-/](\d{1,2})(?:[-/](\d{1,2}))?)$/.exec(
    text,
  )
  if (!m) return
  const year = Number(m[1])
  const month = m[2] ?? m[4]
  const day = m[3] ?? m[5]
  if (!year || (month && (+month < 1 || +month > 12))) return
  if (day && (+day < 1 || +day > new Date(year, +month, 0).getDate())) return
  return [m[1], month?.padStart(2, '0'), day?.padStart(2, '0')].filter(Boolean).join('-')
}

// 表单以本地时间输入，服务保留带时区的 ISO 值。转回本地时间与原始日历日期一起排序。
export function localTime(value: string) {
  if (!value) return ''
  const date = new Date(value)
  if (!Number.isFinite(date.getTime())) return ''
  const pad = (n: number) => String(n).padStart(2, '0')
  const seconds = date.getSeconds() ? ':' + pad(date.getSeconds()) : ''
  return (
    [date.getFullYear(), pad(date.getMonth() + 1), pad(date.getDate())].join('-') +
    ' ' +
    pad(date.getHours()) +
    ':' +
    pad(date.getMinutes()) +
    seconds
  )
}

export function factTime(p: Row, recorded: boolean) {
  if (recorded) {
    const time = localTime(p.recorded)
    return { key: time, label: time || '未记录' }
  }
  const start = localTime(p.from_at)
  const end = localTime(p.to_at)
  const expression = p.event?.trim() || ''
  const range =
    start && end ? start + ' 至 ' + end : start ? '起于 ' + start : end ? '截至 ' + end : ''
  const precision = p.precision && p.precision !== '未知' ? p.precision : ''
  return {
    key: start || end || calendarKey(expression) || '',
    label: [expression, range, precision].filter(Boolean).join(' · ') || '未注明',
  }
}

export function factIndex(data: Data, recorded: boolean) {
  const docs = new Map(data.items.map((d) => [d.id, d]))
  const parts = new Map(
    data.records
      .filter((r) => r.kind === 'entry')
      .flatMap((r) => r.parts)
      .map((part) => [part.id, part]),
  )
  const latest = new Map<string, Row>()
  const uses = new Map<string, Row[]>()
  const issues = new Map<string, number>()
  for (const r of data.records) {
    if (!r.current) continue
    if (r.kind === 'fact' && r.validity !== '已被替代' && (!latest.has(r.prop) || r.active))
      latest.set(r.prop, r)
    if (r.kind === 'use') {
      if (!uses.has(r.prop)) uses.set(r.prop, [])
      uses.get(r.prop)!.push(r)
    }
    if (r.kind === 'issue' && !r.case_pair) issues.set(r.prop, (issues.get(r.prop) || 0) + 1)
  }
  const citation = (use: Row) => {
    const part = parts.get(use.ref)
    return { use, part, doc: part && docs.get(part.item_id) }
  }
  const events = data.records
    .filter((p) => p.kind === 'proposition')
    .map((p) => {
      const fact = latest.get(p.id)
      return {
        p,
        fact,
        state: fact?.state || '无候选',
        subject: p.subject || '',
        topic: p.origin?.topic || '类型未标注',
        time: factTime(p, recorded),
        sources: (uses.get(p.id) || []).map(citation),
        issues: issues.get(p.id) || 0,
      }
    })
  return { citation, events }
}

export type EventRow = ReturnType<typeof factIndex>['events'][number]

export function filterEvents(events: EventRow[], filters: Filters) {
  return events
    .filter(
      (e) =>
        (!filters.subject || e.subject === filters.subject) &&
        (!filters.topic || e.topic === filters.topic) &&
        (!filters.source || e.sources.some((s) => s.doc?.id === filters.source)) &&
        (!filters.state || e.state === filters.state),
    )
    .sort((a, b) => {
      if (!a.time.key || !b.time.key) return Number(!!b.time.key) - Number(!!a.time.key)
      return a.time.key.localeCompare(b.time.key)
    })
}
