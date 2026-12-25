import { useEffect, useState } from 'react'
import { Badge, Button, Notice } from './ui'
import { showDate } from './case-api'
import type { Actions, Report } from './useArguments'

type Turn = {
  seq: number; role: string; kind: string; text: string; refs: string[]
  purpose?: string; risk?: string; reason?: string; repair?: string; dimension?: string; status?: string
}
type Session = {
  id: string; state: string; revision: number; turns: Turn[]; hidden: boolean; current: boolean; uncovered: string[]; expired: boolean
  limit: number; round: number; calls: number; reason?: string; created_at: string; deadline: string
}
export type Practice = { materials: Record<string,string[]>; ready: boolean; binding: string | null; model: string | null; items: Session[] }
const states: Record<string, string> = {
  ENDED: '已结束，未复盘', PAUSED: '已暂停', REVIEWED: '已复盘', WAITING_USER: '等待律师操作',
  QUEUED: '排队中', RUNNING: '生成中', BLOCKED: '执行受阻', PENDING_COST: '用量待核',
  FAILED: '执行失败', STALE: '范围已失效', CANCELLED: '已取消',
}
const names: Record<string, string> = {
  no_followup: '提问结束', statement: '律师陈述', challenge: '模拟发问', answer: '律师回应', revise: '修订回应',
  clarify: '要求澄清', defer: '暂缓回答', outside: '超出范围', check: '中立审查', precheck: '独立预读',
  unanswered: '未回答', object: '律师异议',
  completeness: '事实完整性', accuracy: '表述准确性', sufficiency: '证据充分性',
  adverse: '反向风险', law: '法律适用', burden: '举证责任', consistency: '论证一致性',
  insufficient: '材料不足', pass: '通过', issue: '发现问题', not_run: '未执行',
  major: '重大', normal: '一般', minor: '较低',
}
const card = 'grid min-w-0 gap-3 rounded-xl border border-line bg-white p-4'
const group = 'flex flex-wrap gap-2'

function Replay({ session }: { session: Session }) {
  return <div className="grid min-w-0 gap-2">
    {session.hidden && <Notice tone="amber">材料权限或版本有变化，旧场正文已隐藏。</Notice>}
    {session.turns.map(t => <article key={t.seq} className={'rounded-lg p-3 ' +
      (t.role === 'C19' ? 'bg-amber-50' : t.role === 'C20' ? 'bg-indigo-50' : 'bg-paper')}>
      <b>{t.seq} · {names[t.kind]} {t.risk && ' · ' + names[t.risk]}
        {t.dimension && ' · ' + names[t.dimension]} {t.status && names[t.status]}</b>
      <p className="whitespace-pre-wrap">{t.text}</p>
      {t.purpose && <p>证明目的　{t.purpose}</p>}
      {t.reason && <p>理由　{t.reason}</p>}
      {t.repair && <p>建议　{t.repair}</p>}
      {!!t.refs.length && <div className={group}>{t.refs.map(k => <button type="button" key={k} className="underline text-teal"
        onClick={() => document.getElementById('source-' + k)?.focus()}>核对 {k}</button>)}</div>}
    </article>)}
    {!!session.uncovered.length && <Notice tone="amber">未覆盖　{session.uncovered.join('、')}</Notice>}
    {session.turns.at(-1)?.kind === 'challenge' && <p>最后一问尚未回答，已保留原问题。</p>}
    {session.state !== 'REVIEWED' && <p className="text-sm text-muted">七项独立复盘尚未完成。</p>}
  </div>
}

export function Hearing({ report, data, actions, expanded }: {
  report: Report; data: Practice; actions: Actions; expanded?: boolean
}) {
  const [statement, setStatement] = useState('')
  const [purpose, setPurpose] = useState('')
  const [refs, setRefs] = useState<string[]>([])
  const [limit, setLimit] = useState(1)
  const [text, setText] = useState('')
  const [element, setElement] = useState(report.sources.find(s => s.kind === 'element')?.alias ?? '')
  const [confirmed, confirm] = useState(false)
  const [session, ...history] = data.items
  useEffect(() => {
    confirm(false)
    setRefs([])
    setText('')
  }, [session?.id, session?.revision, data.binding])
  const done = !session || ['REVIEWED','ENDED','CANCELLED','FAILED','STALE'].includes(session.state)
  const wait = session?.state === 'WAITING_USER' && !session.expired
  const last = session?.turns.at(-1)
  const answering = last?.kind === 'challenge'
  const send = (action: string, extra: object = {}) => {
    actions.save('practice', { action, ...(action === 'start' ? {} : { session: session.id, revision: session.revision }), ...extra }, '已更新演练记录。')
  }
  const sources = <fieldset className="grid gap-1">
    <legend className="font-bold">选择本次出示的材料</legend>
    {report.sources.filter(s => s.kind !== 'element' && (!done || data.materials[element]?.includes(s.alias))).map(s =>
      <label key={s.alias} className="flex items-start gap-2"><input type="checkbox" checked={refs.includes(s.alias)}
        onChange={e => { setRefs(e.target.checked ? [...refs,s.alias] : refs.filter(k => k !== s.alias)); confirm(false) }} />
        <span>{s.alias}　{s.text.slice(0, 96)}</span></label>)}
  </fieldset>
  return <details className={card} open={expanded}>
    <summary className="cursor-pointer font-bold text-teal">互动模拟开庭 · 独立演练</summary>
    <fieldset className="mt-3 grid min-w-0 gap-3" disabled={actions.busy}>
      <p>仅本机演练 · {report.issue} · 我方为{report.side === 'claimant' ? '请求方' : '被请求方'}，模拟对象为{report.opponent}。回答不会写入正式论证。</p>
      {session && <>
        <div className={group}><Badge>{states[session.state]}</Badge>
          <span>第 {session.round} / {session.limit} 轮 · 已调用 {session.calls} 次 · 截止 {showDate(session.deadline)}</span></div>
        {session.reason && <Notice tone="amber">{session.reason}</Notice>}
        <Replay session={session} />
        {session.round >= session.limit && <p>已到提问上限。未答项保留在本场记录中。</p>}
        {!done && !session.hidden && wait && <>
          {session.round > 0 && <>
            {sources}
            <textarea className="field" aria-label="本轮回答" maxLength={2000} value={text} placeholder="填写回应、澄清事项或暂缓理由" onChange={e => setText(e.target.value)} />
            <div className={group}>{(answering ? ['answer','clarify','defer','outside'] : ['revise']).map(k =>
              <Button key={k} disabled={!text.trim() || (!refs.length && ['answer','revise'].includes(k))}
                onClick={() => send(k, { text, refs })}>{names[k]}</Button>)}</div>
          </>}
          <div className={group}>
            {session.round < session.limit && last && ['clarify','defer'].includes(last.kind) &&
              <Button onClick={() => send('followup', {confirmed: true})}>确认本机追问</Button>}
            <Button onClick={() => send('pause')}>暂停演练</Button>
            <Button onClick={() => send('review', {confirmed: true})}>{answering ? '标记未答并复盘' : '结束并独立复盘'}</Button>
          </div>
        </>}
        {session.state === 'PAUSED' && !session.expired && !session.hidden && <Button onClick={() => send('resume')}>恢复演练</Button>}
        {!done && session.state !== 'PENDING_COST' && <Button onClick={() => send('end')}>结束本场，不复盘</Button>}
        {session.state === 'REVIEWED' && session.current && !session.hidden && <>
          <textarea className="field" aria-label="复盘异议" placeholder="保留不同意见及依据" value={text} maxLength={2000} onChange={e => setText(e.target.value)} />
          <Button disabled={!text.trim()} onClick={() => send('object', {text})}>记录异议</Button>
        </>}
      </>}
      {!!history.length && <div className={card}>
        <h4 className="font-bold">两场对照 · 仅供复盘</h4>
        <div className="grid gap-2 sm:grid-cols-2">
          {[session, history[0]].map((h,i) => <div key={h.id} className="grid content-start gap-2 rounded-lg bg-paper p-3">
            <strong>{i ? '上次' : '本次'} · {showDate(h.created_at)}</strong>
            {h.hidden ? <p>旧版材料已变化，无法比较。</p> : <>
              <p>重大质疑 {h.turns.filter(t => t.risk === 'major').length} 项 · 需处理的复盘意见 {h.turns.filter(t => t.status && t.status !== 'pass').length} 项</p>
              {h.turns.filter(t => ['challenge','answer','revise','outside','clarify','defer','unanswered'].includes(t.kind))
                .map(t => <p key={t.seq}>{names[t.kind]} · {t.text}</p>)}
            </>}
          </div>)}
        </div>
      </div>}
      {history.map(h => <details key={h.id}><summary>对照上次演练 · {showDate(h.created_at)} · {states[h.state]}</summary><Replay session={h} /></details>)}
      {done && (data.ready ? <>
        <h4 className="font-bold">{session ? '另开场次' : '演练准备'}</h4>
        <select className="field" aria-label="演练要件" value={element} onChange={e => {setElement(e.target.value); setRefs([]); confirm(false)}}>
          {report.sources.filter(s => s.kind === 'element').map(s => <option key={s.alias} value={s.alias}>{s.alias} · {s.text}</option>)}
        </select>
        <textarea className="field" aria-label="演练陈述" placeholder="陈述请求和理由" value={statement} maxLength={2000}
          onChange={e => {setStatement(e.target.value); confirm(false)}} />
        {sources}
        <textarea className="field" aria-label="演练证明目的" placeholder="说明材料的证明目的" maxLength={1000} value={purpose}
          onChange={e => {setPurpose(e.target.value); confirm(false)}} />
        <select className="field" aria-label="提问上限" value={limit} onChange={e => {setLimit(Number(e.target.value)); confirm(false)}}>
          <option value={1}>一轮 · 最多 3 次本机生成</option><option value={2}>最多两轮 · 最多 4 次本机生成</option>
        </select>
        <label><input type="checkbox" checked={confirmed} onChange={e => confirm(e.target.checked)} /> 确认沿用本次范围和立场，仅用本机 {data.model}，30 分钟，费用上限 0 元</label>
        <Button disabled={!confirmed || !statement.trim() || !purpose.trim() || !refs.length}
          onClick={() => send('start', {limit, statement, purpose, element, refs, confirmed, binding: data.binding})}>开始本场演练</Button>
      </> : <Notice tone="amber">未登记独立演练模型，无法开始新场次。</Notice>)}
    </fieldset>
  </details>
}
