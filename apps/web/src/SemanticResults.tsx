import { useState } from 'react'
import type { Passage } from './Workflow'
import { link } from './organize'
import { positionLabel, type Segment } from './parsing'
import { describe } from './suggestions'
import { BudgetWarning, type Policy } from './SemanticPolicy'

export type SemanticUsage = Omit<Policy, 'item_limit' | 'revision'> & {
  case_used: string
  measured: number
}

export function SemanticCost({ usage }: { usage?: SemanticUsage | null }) {
  if (!usage) return null
  return (
    <div className="text-sm text-muted grid gap-1 tabular-nums">
      <p>Flash 本次已结算 ¥{usage.settled} · 预留 ¥{usage.reserved}（含待核对 ¥{usage.pending}） · 本案累计占用 ¥{usage.case_used} / ¥{usage.case_limit}</p>
      <BudgetWarning level={usage.warning} />
      {Number(usage.pending) > 0 && <p>费用尚未核清，保留预占，不自动重发。</p>}
      {!usage.enabled ? <p>本案自动分析已关闭。</p>
        : !usage.available ? <p>当前仅开放本地处理。</p>
        : usage.measured === 0 && <p>暂无已结算的语义结果。仅符合外发、费率和预算条件的新件会自动分析。</p>}
    </div>
  )
}

type Props = {
  groups: Passage[]
  index: Map<string, Segment>
  go: (id: string) => void
}

export type SemanticNote = {
  ids: string[]
  versions: string[]
  subject: string
  time: string
  amounts: string[]
  action: string
  kind: string
  summary: { title: string; category: string; excerpt: string }
  question: string
  related_ids: string[]
  hint: string
}

export function ModelNotes({ notes, groups, index, go, approved }: Props & {
  notes: SemanticNote[]
  approved: (unit: Segment) => string
}) {
  const [ignored, setIgnored] = useState<string[]>([])
  const current = new Map(groups.flatMap(g => g.parts)
    .filter(p => !p.blocked && p.status !== 'REJECT' && index.has(p.id))
    .map(p => [p.id, p.accepted_id ?? p.id]))
  const valid = notes.filter(n => n.ids.length && n.ids.length === n.versions.length &&
    n.ids.every((id, i) => current.get(id) === n.versions[i]) &&
    n.related_ids.every(id => current.has(id)))
  const shown = valid.filter(n => !ignored.includes(JSON.stringify(n)))
  const first = shown[0]
  const covered = new Set(valid.flatMap(n => n.ids))
  const uncovered = [...new Set(groups.flatMap(g => g.parts.map(p => p.id)))].filter(id => !covered.has(id) && index.has(id))
  const categories = [...new Set(shown.map(n => n.kind))]
  return (
    <div className="grid gap-2 text-sm break-words">
      {first && <p><strong>Flash 辅助与本地规则 · 待核　</strong>{first.kind} · {first.summary.title}</p>}
      <p className="text-muted">
        当前范围可回查 {covered.size} 处原文，另有 {uncovered.length} 处没有可用语义建议。
        未覆盖、已忽略或无建议均不表示没有疑点，请继续对照原件核验。
      </p>
      {uncovered.length > 0 && (
        <details>
          <summary className={link}>查看 Flash 未覆盖原文（{uncovered.length} 处）</summary>
          <div className="grid gap-2 max-h-48 overflow-auto">
            {uncovered.map(id => {
              const unit = index.get(id)!
              return <button type="button" key={id} className={link + ' text-left'} onClick={() => go(id)}>
                {positionLabel(unit.location)} ↗　{approved(unit)}
              </button>
            })}
          </div>
        </details>
      )}
      {categories.length > 0 && <p>本次建议类型　{categories.join('、')}</p>}
      {notes.length > valid.length && <p>部分建议超出当前范围或依据已变化，未展示。</p>}
      {first && (
        <details>
          <summary className={link}>查看语义建议（{shown.length} 条）</summary>
          <p className="my-2 text-muted">逐项核对摘要、主体与关系、时间、金额、行为与事件、关键语义、拟证明事项、关联与冲突。修订与忽略仅在本次预览生效，请在编排草稿中核对并保存。</p>
          <div className="max-h-96 overflow-auto divide-y divide-line">
            {shown.map((n, i) => {
              const key = JSON.stringify(n)
              return (
                <article key={key} aria-label={'语义建议 ' + (i + 1)} className="grid gap-2 py-3">
                  <p><strong>{n.summary.category} · {n.summary.title}</strong>　{n.summary.excerpt}</p>
                  <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
                    <dt>主体与关系</dt><dd>{n.subject || '未知'}</dd>
                    <dt>时间</dt><dd>{n.time || '未知'}</dd>
                    <dt>金额</dt><dd>{n.amounts.join('、') || '未知'}</dd>
                    <dt>行为与事件</dt><dd>{n.action || '未知'}</dd>
                    <dt>关键语义</dt><dd>{n.kind}</dd>
                    <dt>关联与冲突</dt><dd>{n.hint || '暂无提示'}</dd>
                  </dl>
                  <label className="grid gap-1">
                    拟证明事项（本次预览）
                    <textarea className="rounded border border-line bg-white p-2" defaultValue={n.question} />
                  </label>
                  {[...new Set([...n.ids, ...n.related_ids])].map(id => {
                    const unit = index.get(id)!
                    return (
                      <button key={id} type="button" className={link + ' text-left'} onClick={() => go(id)}>
                        {n.ids.includes(id) ? '原文' : '关联'} · {positionLabel(unit.location)} ↗　{approved(unit)}
                      </button>
                    )
                  })}
                  <button type="button" className={link + ' justify-self-start'}
                    onClick={() => setIgnored(old => [...old, key])}>本次忽略这条建议</button>
                </article>
              )
            })}
          </div>
        </details>
      )}
      {ignored.length > 0 && <button type="button" className={link + ' justify-self-start'}
        onClick={() => setIgnored([])}>恢复忽略的语义建议</button>}
    </div>
  )
}

export function SemanticResults({ groups, index, go }: Props) {
  // 只读当前阅读稿。分段调整后重新判断，不改变原单元、风险或草稿。
  const notes = groups.flatMap((g) => {
    if (!g.text.trim() || g.parts.some((p) => p.blocked || p.status === 'REJECT')) return []
    const { label, question } = describe(g.text)
    return label === '材料内容' ? [] : [{ group: g, label, question }]
  })
  if (!notes.length) return null
  return (
    <details>
      <summary className={link}>陈述与拟证明事项（{notes.length} 段）</summary>
      <p className="my-2 text-muted">
        本地规则按当前段落提示。承诺、转述和付款陈述均需回看原件，不能据此认定已履行。
      </p>
      <div className="max-h-60 overflow-auto divide-y divide-line" aria-label="陈述依据">
        {notes.map(({ group, label, question }) => (
          <div key={group.parts[0].id} className="py-2 grid gap-1 break-words">
            <div>
              <strong>{label}</strong>　{question}
            </div>
            <p>{group.text}</p>
            <div className="flex gap-3 flex-wrap">
              {group.parts.map(({ id }) => {
                const source = index.get(id)
                return (
                  source && (
                    <button key={id} type="button" className={link} onClick={() => go(id)}>
                      回看{positionLabel(source.location)} ↗
                    </button>
                  )
                )
              })}
            </div>
          </div>
        ))}
      </div>
    </details>
  )
}
