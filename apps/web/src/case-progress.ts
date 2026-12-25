import type { Data, Row } from './organize'

// 收件核对、人工纳入和事实确认是三种独立动作，不能由解析完成状态推算。
export function caseProgress(data: Data) {
  const pending = data.items.filter((item) => item.source_check !== 'CHECKED')
  const current = data.records.filter((r) => r.current)
  const usable = current.filter((r) => !r.impact)
  const units = new Set(usable.filter((r) => r.kind === 'unit').map((r) => r.id))
  const included = usable
    .filter((r) => r.kind === 'material' && r.state === '已纳入')
    .flatMap((r) => r.units.filter((id) => units.has(id)))
  const entries = usable.filter((r) => r.kind === 'entry' && r.state === '已确认')
  // 与事实账本一致，每个命题只计首选的当前版本。
  const latest = new Map<string, Row>()
  for (const row of current) {
    if (row.kind === 'fact' && (row.active || !latest.has(row.prop))) latest.set(row.prop, row)
  }
  const facts = [...latest.values()]
  return {
    total: data.items.length,
    pending: pending.length,
    batch: pending[0]?.submission_id,
    checked: data.items.length - pending.length,
    included: new Set(included).size,
    entries: entries.length,
    facts: facts.length,
    confirmed: facts.filter((r) => r.premise).length,
    conflicts: current.filter((r) => r.kind === 'issue' && !['律师已处理', '排除冲突'].includes(r.state)).length,
    affected: current.filter((r) => r.kind === 'entry' && r.state !== '已撤销' && r.impact).length,
    review: data.items.find((d) =>
      d.source_check === 'CHECKED' && d.actions.some((a) => ['edit_split', 'verify_material'].includes(a)),
    )?.id,
    organize: data.actions.some((a) => ['edit_split', 'confirm_split'].includes(a)),
  }
}
