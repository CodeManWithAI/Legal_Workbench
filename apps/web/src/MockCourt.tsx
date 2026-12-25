import { lazy, Suspense, useMemo, useState } from 'react'
import { courtStages, type CourtStage } from './court'
import type { EvidenceProps } from './EvidenceSources'
import { link, type Props } from './organize'
import { Badge, Button, Notice, Section } from './ui'

const PracticeRuns = lazy(() => import('./Arguments').then(m => ({ default: m.PracticeRuns })))
const prompts = [
  ['本场争点', '这次要澄清哪个问题？可以从右侧已确认事实中选取依据。'],
  ['开庭陈述', '说明我方立场、请求以及支持请求的关键事实。'],
  ['证明目的', '逐项说明所选原文与争点的联系，以及它能证明到什么范围。'],
  ['质证意见与回应', '材料来源、完整性或关联性有哪些疑问？记录可能的质疑和你的回应。'],
  ['辩论意见', '对方可能提出的最有力解释是什么？结合依据回应，并说明仍存的分歧。'],
  ['最后陈述', '用简短的话重申请求、主要依据和仍需核实的事项。'],
]
const fields = [[0], [1], [2, 3], [4], [5]]
const checks = [
  ['事实完整性', '关键人物、时间和事件是否交代清楚？'],
  ['表述准确性', '金额、日期和原话是否与原文一致？'],
  ['证据充分性', '每项主张能否指向具体材料？'],
  ['反向风险', '是否回应了不利材料和其他可能解释？'],
  ['法律适用', '引用的条文、版本和适用时点是否核对过？'],
  ['举证责任', '双方各需说明哪些事实，尚缺什么依据？'],
  ['论证一致性', '最后陈述与开庭请求、质证意见是否一致？'],
]
type Workspace = EvidenceProps & Pick<Props, 'locate'> & {
  stage: CourtStage
  move: (stage: CourtStage) => void
}

export default function MockCourt(workspace: Workspace) {
  const { ctx, stage, move, data, locate, base } = workspace
  const step = courtStages.indexOf(stage)
  const [notes, setNotes] = useState<Record<number, string>>({})
  const [review, setReview] = useState<Record<string, string>>({})
  const [followUp, setFollowUp] = useState('')
  const [chosen, choose] = useState<string[]>([])
  const [query, search] = useState('')
  const [interactive, setInteractive] = useState(false)
  const { facts, byId } = useMemo(() => ({
    facts: data.records.filter(r => r.kind === 'fact' && r.premise),
    byId: new Map(data.records.map(r => [r.id, r])),
  }), [data])
  const selected = facts.filter(r => chosen.includes(r.id))
  const results = facts.filter(r => (r.statement + ' ' + (r.amount || '')).includes(query.trim()))
  const filled = prompts.filter((_, i) => notes[i]?.trim()).length
  const pending = checks.filter(([name]) => review[name] !== '已核对')
  const report = stage === '庭审复盘报告'
  const checking = stage === '中立审查'
  function edit() {
    if (Object.keys(review).length) setReview({})
  }
  const summary = <dl className="grid gap-3">
    {prompts.map(([title], i) => <div key={title} className="border-b border-line pb-3">
      <dt className="flex items-center justify-between gap-2">
        <strong>{title}</strong>
        <button className={link} onClick={() => move(courtStages[fields.findIndex(row => row.includes(i))])}>编辑</button>
      </dt>
      <dd className="mt-1 whitespace-pre-wrap">{notes[i]?.trim() || '未填写'}</dd>
    </div>)}
  </dl>
  return <div data-mock-court="" className="grid min-w-0 gap-4 leading-6 [overflow-wrap:anywhere]">
    <div className="rounded-xl border border-line bg-white px-4 py-3">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <Badge tone="green">自主演练</Badge>
        <strong className="mr-auto">第 {step + 1} / {courtStages.length} 步 · {stage}</strong>
        <span className="text-sm text-muted" role="status">已填写 {filled} / {prompts.length}　已自查 {Object.keys(review).length} / {checks.length}</span>
      </div>
      <div className="my-3 flex gap-1.5" aria-hidden="true">
        {courtStages.map((name, i) => <span key={name} className={'h-1 flex-1 rounded-full ' +
          (i === step ? 'bg-teal' : 'bg-line')} />)}
      </div>
      <p className="text-sm text-muted">手写内容仅保留在本页，切换环节或窗口可继续。刷新或离开模拟法庭会清空，不写入案卷。</p>
    </div>
    {stage === '模拟开庭' && ctx.options.case_arguments && <Section title="互动质证"
      sub="使用已授权的论证材料，独立记录本机场次。自主演练笔记不会带入。">
      {interactive ? <Suspense fallback={<p role="status">正在载入互动质证…</p>}>
        <PracticeRuns {...workspace} />
      </Suspense> : <Button onClick={() => setInteractive(true)}>选择论证记录</Button>}
    </Section>}
    <div className="grid min-w-0 items-start gap-4 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      <Section title={stage} sub={checking ? '对照本场陈述和原文逐项自查。修改陈述或所选依据后需重新核对。'
        : report ? '按本次填写内容汇总，未填和待核事项仍会列出。' : undefined}>
        <div className="grid min-w-0 gap-4">
          {fields[step]?.map(i => <label key={i} className="grid min-w-0 gap-2">
            <strong>{prompts[i][0]}</strong>
            <textarea className="field resize-y" rows={i === 0 ? 4 : 6} maxLength={4000}
              aria-label={prompts[i][0]} placeholder={prompts[i][1]} value={notes[i] ?? ''}
              onChange={e => { edit(); setNotes({ ...notes, [i]: e.target.value }) }} />
          </label>)}
          {!checking && !report && step > 0 && <details>
            <summary className={link}>回看本场笔记</summary>
            <div className="mt-3">{summary}</div>
          </details>}
          {checking && <>
            <details open><summary className={link}>本场陈述与回应</summary><div className="mt-3">{summary}</div></details>
            {checks.map(([name, question]) => <label key={name} className="flex flex-wrap items-center gap-2 border-b border-line pb-3">
              <span className="min-w-0 flex-1 basis-52"><strong>{name}</strong><span className="block text-sm text-muted">{question}</span></span>
              <select className="field !w-auto" aria-label={name} value={review[name] || ''}
                onChange={e => {
                  const next = { ...review }
                  if (e.target.value) next[name] = e.target.value
                  else delete next[name]
                  setReview(next)
                }}>
                <option value="">未核对</option><option>已核对</option><option>待核</option>
              </select>
            </label>)}
            <label>待核事项和补证计划
              <textarea className="field" rows={3} maxLength={2000} value={followUp} onChange={e => setFollowUp(e.target.value)} />
            </label>
          </>}
          {report && <>
            <Notice tone={filled < prompts.length || pending.length || !selected.length ? 'amber' : 'green'}>
              未填写 {prompts.length - filled} 项 · 已选事实 {selected.length} 条 · 仍需核对 {pending.length} 项
            </Notice>
            {summary}
            <h3 className="font-bold">中立审查 · 人工自查</h3>
            <div className="grid gap-2 sm:grid-cols-2">
              {checks.map(([name]) => <div key={name}>{name}　<Badge tone={review[name] === '已核对' ? 'green' : 'amber'}>{review[name] || '未核对'}</Badge></div>)}
            </div>
            <strong>待核事项和补证计划</strong>
            <p className="whitespace-pre-wrap">{followUp.trim() || '未填写'}</p>
          </>}
          <div className="flex flex-wrap justify-between gap-2 border-t border-line pt-4">
            {step > 0 && <Button onClick={() => move(courtStages[step - 1])}>上一步</Button>}
            {report ? <Button onClick={() => move('庭前准备')}>返回庭前准备</Button> :
              <Button tone="primary" onClick={() => move(courtStages[step + 1])}>下一步 · {courtStages[step + 1]}</Button>}
          </div>
          {step <= 1 && <p className="text-sm text-muted">{ctx.options.case_arguments
            ? '如需模型发问，请在「模拟开庭」中选择已授权的论证记录。'
            : '当前未开启法律论证。互动质证还需有效论证记录、本案演练授权与本机模型。自主演练可直接使用。'}</p>}
        </div>
      </Section>
      <Section title={'本场依据 · ' + selected.length} sub={'本案有 ' + facts.length + ' 条已确认且有效的事实'}>
        <div className="grid min-w-0 gap-3">
          {step === 0 && facts.length > 0 && <>
            <input type="search" className="field" aria-label="查找已确认事实" placeholder="按事实内容或金额查找"
              value={query} onChange={e => search(e.target.value)} />
            <div className="grid max-h-64 gap-1 overflow-y-auto">
              {results.map(r => <label key={r.id} className="flex cursor-pointer items-start gap-2 rounded-lg p-2 hover:bg-paper">
                <input type="checkbox" className="mt-1" checked={chosen.includes(r.id)}
                  onChange={e => { edit(); choose(e.target.checked ? [...chosen, r.id] : chosen.filter(id => id !== r.id)) }} />
                <span>{r.statement}{r.amount && ' · ¥' + r.amount}</span>
              </label>)}
              {!results.length && <p className="text-muted">没有匹配的事实，请更换关键词。</p>}
            </div>
          </>}
          {!facts.length && <p>可先手写争点，或在<a className={link} href={base + '?tab=证据材料库&view=事实账本'}
            target="_blank" rel="noopener noreferrer">事实账本 ↗</a>核对事实后再来选取依据。</p>}
          {!selected.length && !!facts.length && <p className="text-muted">在庭前准备勾选事实后，可在各环节对照原文。</p>}
          {step !== 0 && <button className={link + ' text-left'} onClick={() => move('庭前准备')}>调整本场依据</button>}
          {selected.map(r => <article key={r.id} className="grid min-w-0 gap-2 rounded-lg bg-paper p-3">
            <strong>{r.statement}{r.amount && ' · ¥' + r.amount}</strong>
            {r.uses.map(id => {
              const u = byId.get(id)
              return u?.kind === 'use' && u.current && !u.impact
                ? <button key={id} className={link + ' text-left'} onClick={() => locate(u.ref)}>
                    {u.direction} · {u.quote}　定位原文 ↗
                  </button>
                : <span key={id}>引用待核，请回事实账本核对。</span>
            })}
          </article>)}
        </div>
      </Section>
    </div>
  </div>
}
