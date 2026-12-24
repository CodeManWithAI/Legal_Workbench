import { useState } from 'react'
import { showDate } from './case-api'
import { Field } from './Controls'
import { EvidenceSources, type EvidenceProps } from './EvidenceSources'
import { SourceLink } from './LegalCitations'
import { link } from './organize'
import { ReasoningEditor } from './ReasoningEditor'
import { useReasoning, type Board, type Row, type Save } from './useReasoning'
import { Badge, Button, Notice, Section } from './ui'

const states = { DRAFT: '待审核', CONFIRMED: '律师确认', REJECTED: '已驳回', STALE: '需复核' }
const tones = { DRAFT: 'amber', CONFIRMED: 'green', REJECTED: 'neutral', STALE: 'red' } as const
const block = 'grid min-w-0 content-start gap-3 rounded-lg border border-line p-4'
const columns = 'md:grid md:grid-cols-[1.3fr_1.25fr_1fr_1fr_0.8fr] md:items-center'

function Review({ row, board, workspace, busy, save, error }: {
  row: Row; board: Board; workspace: EvidenceProps; busy: boolean; save: Save; error: string
}) {
  const [reason, change] = useState('')
  const canConfirm = !!(row.burden && row.citation_ids.length &&
    ((row.fact_ids.length && row.support_ids.length) || row.gap))
  const decide = (decision: string) => save('decision', { decision, reason: reason.trim() }, row)
  const assignable = row.state === 'CONFIRMED' || row.state === 'DRAFT'
  return (
    <div className="grid min-w-0 gap-4 border-t border-line pt-4">
      <div className="grid min-w-0 items-start gap-4 lg:grid-cols-2">
        <div className={block}>
          <h3 className="font-bold">律师判断</h3>
          {row.reviewed_at && (
            <div>
              <p className="mb-1 text-muted">{row.state === 'STALE' && '历史意见 · '}{row.reviewer} · {showDate(row.reviewed_at)}</p>
              <p>{row.decision_reason}</p>
            </div>
          )}
          {row.state === 'DRAFT' && <>
            {!canConfirm && <Notice>确认前请关联已核验的法律依据并填写举证责任。缺少已核事实或支持证据时，还须填写证据缺口。</Notice>}
            <Field label="判断理由">
              <textarea value={reason} onChange={e => change(e.target.value)} rows={2} className="field" maxLength={1000} />
            </Field>
            <div className="flex flex-wrap gap-3">
              <Button tone="primary" disabled={busy || !reason.trim() || !canConfirm} onClick={() => decide('confirm')}>确认要件分析</Button>
              <Button disabled={busy || !reason.trim()} onClick={() => decide('reject')}>驳回分析</Button>
            </div>
          </>}
          {row.history.length > 0 && <details>
            <summary className={link}>历史记录 · {row.history.length}</summary>
            {row.history.map(h => (
              <p key={h.revision} className="mt-3 border-t border-line pt-2">
                第 {h.revision} 版 · {states[h.state]} · {h.reviewer} · {showDate(h.at)}
                <br />{h.element}{h.decision_reason && ' · ' + h.decision_reason}
              </p>
            ))}
          </details>}
        </div>
        <div className={block}>
          <div className="flex flex-wrap justify-between gap-2">
            <h3 className="font-bold">补证任务 · {row.tasks.length}</h3>
            <button className={link} onClick={() => workspace.ctx.open(workspace.base + '?tab=证据收件&tasks=open')}>查看本案任务</button>
          </div>
          <p className="text-muted">指派任务不会授予上传或阅卷权限。请在「团队与权限」核对授权。</p>
          {row.tasks.map(t => <p key={t.id}>{t.title} · {t.display_name} · {t.state === 'open' ? '待处理' : '待核验'}</p>)}
          {assignable && <details open={!row.tasks.length && !!row.gap}>
            <summary className={link}>新增补证任务</summary>
            <form className="mt-3 grid min-w-0 gap-2" onSubmit={e => {
              e.preventDefault()
              const form = new FormData(e.currentTarget)
              save('task', { title: String(form.get('title')).trim(), owner_id: form.get('owner_id') }, row)
            }}>
              <p className="text-muted">说明会向负责人显示，请只填写履行任务所需的信息。</p>
              <Field label="补证说明">
                <textarea className="field" rows={2} name="title" required maxLength={300} />
              </Field>
              <div className="flex flex-wrap gap-3">
                <select className="field min-w-0 flex-1" name="owner_id" aria-label="任务负责人" defaultValue="" required>
                  <option value="" disabled>选择负责人</option>
                  {board.people.map(p => <option key={p.owner_id} value={p.owner_id}>{p.display_name}</option>)}
                </select>
                <Button type="submit" disabled={busy}>派发补证</Button>
              </div>
            </form>
          </details>}
        </div>
      </div>
      {error && <div role="alert"><Notice tone="red">{error}</Notice></div>}
    </div>
  )
}

function Basis({ row, board, workspace }: { row: Row; board: Board; workspace: EvidenceProps }) {
  const citations = board.citations.filter(c => row.citation_ids.includes(c.id))
  const facts = board.facts.filter(f => row.fact_ids.includes(f.id))
  const evidence = (ids: string[], empty: string) => {
    const sources = board.sources.filter(s => ids.includes(s.id))
    return sources.length ? <EvidenceSources sources={sources} workspace={workspace} /> : <p className="text-muted">{empty}</p>
  }
  return (
    <>
      {row.warnings.length > 0 && <Notice tone={row.state === 'STALE' ? 'red' : 'amber'}>{row.warnings.join('。')}</Notice>}
      <div className="grid min-w-0 gap-x-6 gap-y-2 rounded-lg bg-paper p-4 lg:grid-cols-2">
        <p><strong>诉讼请求　</strong>{row.claim}</p>
        <p><strong>争议焦点　</strong>{row.issue}</p>
        <p><strong>举证责任　</strong>{row.burden || '待核对'}</p>
        <p><strong>分析说明　</strong>{row.reason || '暂无记录'}</p>
        <p><strong className="text-rust">证据缺口　</strong>{row.gap || '暂未记录'}</p>
        <p><strong>补证建议　</strong>{row.advice || '暂未记录'}</p>
      </div>
      <div className="grid min-w-0 gap-4 lg:grid-cols-2">
        <div className={block}>
          <h3 className="font-bold">法律依据 · {citations.length}</h3>
          {citations.map(c => (
            <div key={c.id}>
              <p>{c.title} · {c.locator} · {c.version}</p>
              <p className="text-muted">适用时点 {c.as_of}　<SourceLink url={c.url} /></p>
            </div>
          ))}
          {!citations.length &&
            <button className={link + ' justify-self-start'} onClick={() => workspace.ctx.open(workspace.base + '?tab=法律检索')}>前往法律检索核验公开引用</button>}
        </div>
        <div className={block}>
          <h3 className="font-bold">已核事实 · {facts.length}</h3>
          {!facts.length && <p className="text-muted">未关联当前有效的律师确认事实。</p>}
          {facts.map(f => (
            <details key={f.id}>
              <summary>{f.text} <span className="text-teal">查看依据</span></summary>
              {evidence(f.source_ids, '未找到可回查原文。')}
            </details>
          ))}
        </div>
        <div className={block}>
          <h3 className="font-bold text-teal">支持证据</h3>
          {evidence(row.support_ids, '没有已关联的有效支持证据。')}
        </div>
        <div className={block}>
          <h3 className="font-bold text-rust">反向证据</h3>
          {evidence(row.counter_ids, '暂无有效反向证据，仍需核查异议。')}
        </div>
      </div>
    </>
  )
}

export default function Reasoning(workspace: EvidenceProps & { argue?: (id: string) => void }) {
  const { board, busy, selected, select, editor, open, save, error, notice, reload } = useReasoning(workspace)
  if (!board) return error
    ? <Notice tone="red">{error} <Button onClick={reload}>重新载入</Button></Notice>
    : <p role="status">正在核对本案最新依据…</p>
  const { rows } = board
  const row = rows.find(r => r.id === selected) ?? rows[0]
  const start = (value: NonNullable<typeof editor>) => {
    open(value)
    window.scrollTo(0, 0)
  }
  return (
    <div className="grid min-w-0 gap-4 leading-6 [overflow-wrap:anywhere]">
      {editor ? <ReasoningEditor {...editor} board={board} workspace={workspace} busy={busy} save={save} cancel={() => open()} error={error} /> : <>
        <Section title="诉请与争议焦点" sub="逐项核对依据、反向材料和证据缺口。律师确认仅记录本案判断。"
          action={<div className="flex flex-wrap gap-2">
            <Button onClick={reload} disabled={busy}>刷新矩阵</Button>
            <Button tone="primary" disabled={busy} onClick={() => start({})}>新增要件</Button>
          </div>}>
          {notice && <div role="status" className="mb-3"><Notice tone="green">{notice}</Notice></div>}
          {board.claim && <p className="mb-3">客户目标 · {board.claim}</p>}
          {!!rows.length && <div className="max-h-80 overflow-auto rounded-lg border border-line">
            <div className={columns + ' sticky top-0 hidden gap-3 bg-paper p-3 text-xs font-medium text-muted'}>
              <span>诉讼请求 / 争点</span><span>法律要件</span><span>事实 / 支持 / 反向</span><span>证据缺口</span><span>律师判断</span>
            </div>
            {rows.map(r => (
              <button key={r.id} type="button" aria-pressed={r.id === row.id}
                onClick={() => select(r.id)}
                className={columns + ' grid w-full gap-2 border-t border-line p-3 text-left hover:bg-paper aria-pressed:bg-[#eef0ff] md:gap-3'}>
                <span><b>{r.claim}</b><br />{r.issue}</span>
                <strong>{r.element}</strong>
                <span className="tabular-nums">
                  <span className="md:hidden">事实 / 支持 / 反向　</span>
                  {r.state === 'STALE' ? '待复核' : [r.fact_ids.length, r.support_ids.length, r.counter_ids.length].join('　/　')}
                </span>
                <span className="line-clamp-2 text-muted"><span className="md:hidden">缺口　</span>{r.gap || '暂未记录'}</span>
                <span><Badge tone={tones[r.state]}>{states[r.state]}</Badge></span>
              </button>
            ))}
          </div>}
          <details className={rows.length ? 'mt-4' : ''} open={!rows.length}>
            <summary className={link}>按案型查看本地核查建议 · {board.suggestions.length}</summary>
            <div className="mt-3 grid gap-3 lg:grid-cols-3">
              {board.suggestions.map((s, i) => (
                <div className={block} key={i + s.element}>
                  {s.advice.startsWith('【') && <p className="text-sm text-teal">{s.advice.split('】')[0].slice(1)}</p>}
                  <h3 className="font-bold">{s.issue}</h3>
                  <p>{s.element}</p>
                  <p className="text-muted">举证责任建议 · {s.burden}</p>
                  <Button disabled={busy} onClick={() => start({ suggestion: s })}>采用建议并编辑</Button>
                </div>
              ))}
            </div>
          </details>
        </Section>
        {row && <Section title={row.element} sub={'第 ' + row.revision + ' 版 · ' + states[row.state]}
          action={<div className="flex flex-wrap gap-2">
            <Button disabled={busy} onClick={() => start({ row })}>修订要件</Button>
            {workspace.argue && row.state === 'CONFIRMED' &&
              <Button tone="primary" disabled={busy} onClick={() => workspace.argue?.(row.id)}>进入法律论证</Button>}
          </div>}>
          <div className="grid min-w-0 gap-4">
            <Basis row={row} board={board} workspace={workspace} />
            <Review key={row.id + ':' + row.revision} {...{ row, board, workspace, busy, save, error }} />
          </div>
        </Section>}
      </>}
    </div>
  )
}
