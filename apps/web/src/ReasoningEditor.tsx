import { useState } from 'react'
import { Field } from './Controls'
import { EvidenceSources, type EvidenceProps } from './EvidenceSources'
import { SourceLink } from './LegalCitations'
import { Button, Notice, Section } from './ui'
import type { Board, Fields, Row, Save, Suggestion } from './useReasoning'

type Props = {
  board: Board; workspace: EvidenceProps; busy: boolean; save: Save; cancel: () => void
  row?: Row; suggestion?: Suggestion; error: string
}
type Direction = 'support' | 'counter' | ''
type Chosen = Record<string, Direction>

export function ReasoningEditor({ board, workspace, busy, save, cancel, row, suggestion, error }: Props) {
  const [query, filter] = useState('')
  const [chosen, choose] = useState<Chosen>(() => Object.fromEntries(board.sources.map(s => [
    s.id, row?.support_ids.includes(s.id) ? 'support' : row?.counter_ids.includes(s.id) ? 'counter' : '',
  ])))
  const relevant = board.sources.filter(s => (s.name + ' ' + s.quote).includes(query.trim()))
  const ids = (value: Direction) => Object.keys(chosen).filter(id => chosen[id] === value)
  const defaults = row ?? suggestion
  return (
    <Section title={row ? '修订要件' : '新增要件'} sub="一行记录一个待证要件。诉讼请求、争议焦点与法律要件为必填项。">
      <form onSubmit={e => {
        e.preventDefault()
        const form = new FormData(e.currentTarget)
        const text = (k: keyof Fields) => String(form.get(k) ?? '').trim()
        const fields: Fields = {
          claim: text('claim'), issue: text('issue'), element: text('element'), burden: text('burden'),
          reason: text('reason'), gap: text('gap'), advice: text('advice'),
          fact_ids: form.getAll('fact').map(String), citation_ids: form.getAll('citation').map(String),
          support_ids: ids('support'), counter_ids: ids('counter'),
        }
        save(row ? 'edit' : 'create', fields, row)
      }}>
        <fieldset className="grid min-w-0 gap-5" disabled={busy}>
          {suggestion && <Notice>已带入本地核查建议。请按本案争点、适用法规和实际材料修改，尤其要核对举证责任。</Notice>}
          {row?.state === 'STALE' && <Notice>已移除失效的关联项。请重新选择适用版本，保存后须再次审核。</Notice>}
          <div className="grid gap-3 lg:grid-cols-2">
            <Field label="诉讼请求">
              <input name="claim" className="field" defaultValue={row?.claim ?? board.claim?.slice(0, 300)} maxLength={300} required />
            </Field>
            <Field label="争议焦点">
              <input name="issue" className="field" defaultValue={defaults?.issue} maxLength={300} required />
            </Field>
            <Field label="法律要件">
              <textarea name="element" className="field" rows={2} defaultValue={defaults?.element} maxLength={300} required />
            </Field>
            <Field label="举证责任">
              <textarea name="burden" className="field" rows={2} defaultValue={defaults?.burden} maxLength={300} />
            </Field>
          </div>
          <div className="grid items-start gap-4 border-t border-line pt-4 lg:grid-cols-2">
            <div className="grid min-w-0 gap-2">
              <h3 className="font-bold">法律依据 · 已核验版本</h3>
              {!board.citations.length && <p className="text-muted">暂无法律依据。可先保存草稿，再到法律检索登记并核验公开引用。</p>}
              <div className="grid max-h-56 gap-2 overflow-auto">
                {board.citations.map(c => (
                  <div key={c.id} className="rounded-lg border border-line p-3">
                    <label className="flex items-start gap-2">
                      <input className="mt-1" type="checkbox" name="citation" value={c.id} defaultChecked={row?.citation_ids.includes(c.id)} />
                      <span>{c.title} · {c.locator} · {c.version} · 适用时点 {c.as_of}</span>
                    </label>
                    <SourceLink url={c.url} />
                  </div>
                ))}
              </div>
            </div>
            <div className="grid min-w-0 gap-2">
              <h3 className="font-bold">关联事实 · 律师已确认</h3>
              {!board.facts.length && <p className="text-muted">暂无有效已确认事实。请在事实账本核验，或先记录缺口。</p>}
              <div className="grid max-h-56 gap-2 overflow-auto">
                {board.facts.map(f => (
                  <div key={f.id} className="rounded-lg border border-line p-3">
                    <label className="flex items-start gap-2">
                      <input className="mt-1" type="checkbox" name="fact" value={f.id} defaultChecked={row?.fact_ids.includes(f.id)} />
                      {f.text}
                    </label>
                    <details>
                      <summary className="text-teal">核对事实依据 · {f.source_ids.length} 段</summary>
                      <EvidenceSources sources={board.sources.filter(s => f.source_ids.includes(s.id))} workspace={workspace} />
                    </details>
                  </div>
                ))}
              </div>
            </div>
          </div>
          <div className="grid min-w-0 gap-3 border-t border-line pt-4">
            <div className="flex flex-wrap items-center gap-3">
              <h3 className="mr-auto font-bold">本案原文 · 已选支持 {ids('support').length} 段、反向 {ids('counter').length} 段</h3>
              <input className="field min-w-0 max-w-72" aria-label="筛选本案原文" placeholder="按文件名或原文筛选"
                value={query} onChange={e => filter(e.target.value)} />
            </div>
            <div className="grid max-h-96 gap-2 overflow-auto">
              {!relevant.length && <p className="text-muted">{query.trim() ? '未找到匹配的原文。' : '暂无获准且已纳入的原文。'}</p>}
              {relevant.map(s => (
                <div key={s.id} className="grid min-w-0 items-start gap-3 rounded-lg bg-paper p-3 sm:grid-cols-[1fr_8rem]">
                  <EvidenceSources sources={[s]} workspace={workspace} />
                  <select className="field" aria-label={'证据方向 · ' + s.name + ' · ' + s.quote.slice(0, 32)}
                    value={chosen[s.id]} onChange={e => choose({ ...chosen, [s.id]: e.target.value as Direction })}>
                    <option value="">不关联</option>
                    <option value="support">支持证据</option>
                    <option value="counter">反向证据</option>
                  </select>
                </div>
              ))}
            </div>
          </div>
          <div className="grid gap-3 lg:grid-cols-2">
            <Field label="证据缺口">
              <textarea name="gap" className="field" rows={2} maxLength={1000} defaultValue={row?.gap} />
            </Field>
            <Field label="补证建议">
              <textarea name="advice" className="field" rows={2} maxLength={1000} defaultValue={defaults?.advice} />
            </Field>
          </div>
          <Field label="分析说明">
            <textarea name="reason" className="field" rows={2} maxLength={1000} defaultValue={row?.reason} />
          </Field>
          {error && <div role="alert"><Notice tone="red">{error}</Notice></div>}
          <div className="flex flex-wrap items-center justify-end gap-3 border-t border-line pt-4">
            {row && <p className="mr-auto text-muted">保存后需重新审核，历史决定可查。</p>}
            <Button onClick={cancel}>取消编辑</Button>
            <Button type="submit" tone="primary">保存要件草稿</Button>
          </div>
        </fieldset>
      </form>
    </Section>
  )
}
