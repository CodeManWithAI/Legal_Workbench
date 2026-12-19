import { useState } from 'react'
import { Badge, Button, Notice, Section } from './ui'
import { type Props, type Row, type Part, link, stamp, card } from './organize'
import { Origins, Issues } from './Origins'

export type Sheet = Props & {
  p: Row
  rows: Row[]
  uses: Row[]
  refs: Part[]
  jump: (ref: string) => void
  url: string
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
          {n + 1} · 第 {r.page} 页 · {r.quote.slice(0, 50)}
        </option>
      ))}
    </>
  )
}
export function Ledger(props: Props & { section: string }) {
  const { data, can, go, send, busy, section } = props
  const [id, choose] = useState('')
  const ps = data.records.filter((r) => r.kind === 'proposition')
  const p = ps.find((r) => r.id === id) || ps[0]
  const entries = data.records.filter((r) => r.kind === 'entry')
  const refs = entries
    .filter((r) => r.current && !r.impact && r.state === '已确认')
    .flatMap((r) => r.parts)
  function jump(ref: string) {
    const part = entries.flatMap((e) => e.parts).find((x) => x.id === ref)
    if (part) go(part.item_id, part)
  }
  const facts = section === '事实账本'
  const rows = data.records.filter((r) => p && r.prop === p.id)
  const uses = rows.filter((r) => r.kind === 'use' && r.current && !r.impact)
  const url = p ? 'propositions/' + p.id : ''
  const sheet: Sheet = { ...props, p, rows, uses, refs, jump, url }
  const writer = data.actions.includes('edit_split') || data.actions.includes('verify_fact')
  const fields = (create: boolean) => (
    <>
      <label>
        证据原文
        <select className="field" required name="ref">
          <option value="">请选择已确认的原文</option>
          <Refs refs={refs} />
        </select>
      </label>
      <label>
        拟证明事项
        <input className="field" required name="purpose" placeholder="这一段能说明什么" />
      </label>
      <div className="grid md:grid-cols-2 gap-2">
        <label>
          用途
          <select name="direction" className="field">
            {options(['正向', '反向', '待核'])}
          </select>
        </label>
        <label>
          原始来源
          <select name="source_type" className="field">
            {options(['当事人陈述', '证人陈述', '文书', '交易', '沟通', '裁判记载', '其他'])}
          </select>
        </label>
      </div>
      <input name="speaker" placeholder="说话者或原始记录人，未知留空" className="field" />
      {create && (
        <details>
          <summary className={link}>主体与事件时间</summary>
          <div className="mt-2 grid gap-2">
            <input name="subject" placeholder="涉及主体，同名不自动归并" className="field" />
            <input name="event" placeholder="原始时间表述，例如上个月" className="field" />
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
              {ps.map((q) => (
                <option key={q.id} value={q.id}>
                  接续 · {q.question}
                </option>
              ))}
            </select>
          </div>
        </details>
      )}
      {data.actions.includes('verify_fact') && (
        <label>
          <input type="checkbox" name="lawyer" defaultChecked /> 以律师身份核验证据用途
        </label>
      )}
    </>
  )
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
      if (create) choose(saved)
      f.reset()
      f.closest('details')?.removeAttribute('open')
    }
  }
  return (
    <div className="grid items-start gap-4 lg:grid-cols-[minmax(16rem,1fr)_2fr]">
      <Section title="待证命题" sub="每个问题分别核对，陈述与发生经过分开记录。">
        {writer && facts && (
          <details className="mb-4">
            <summary className={link}>＋ 新建命题</summary>
            <form className="grid gap-3 mt-3" onSubmit={(e) => save(e, true)}>
              <input
                className="field"
                name="question"
                required
                placeholder="待证问题，例如是否实际还款"
              />
              {fields(true)}
              <Button tone="primary" type="submit" disabled={busy}>
                保存命题
              </Button>
            </form>
          </details>
        )}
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
      </Section>
      {!p ? (
        <Notice>请先从正式证据条目中选择原文，在事实账本建立命题。</Notice>
      ) : (
        <div className="grid gap-4 min-w-0" key={p.id}>
          <Section
            title={p.question}
            sub={
              '主体 ' +
              (p.subject || '待核') +
              ' · 事件 ' +
              (p.event || '未知') +
              ' · 记录 ' +
              (p.recorded || '未知')
            }
          >
            {(p.from_at || p.to_at) && (
              <p>
                发生范围　{p.from_at || '未知'} 至 {p.to_at || '未知'} · {p.precision}
              </p>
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
                    <button className={link} onClick={() => jump(u.ref)}>
                      定位原文 ↗
                    </button>
                    {facts && !u.impact && can(u.items, 'verify_fact') && (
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
                  <form onSubmit={(e) => save(e, false)} className="grid gap-3 mt-2">
                    {fields(false)}
                    <Button disabled={busy} type="submit">
                      添加依据
                    </Button>
                  </form>
                </details>
              )}
            </div>
          </Section>
          {facts ? (
            <Facts {...sheet} />
          ) : section === '来源分组' ? (
            <Origins {...sheet} />
          ) : (
            <Issues {...sheet} />
          )}
        </div>
      )}
    </div>
  )
}

function Facts(s: Sheet) {
  const { data, rows, uses, send, busy, can, p, url, jump } = s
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
            {r.source === 'FIXTURE'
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
          <button key={u.id} className={link + ' text-left'} onClick={() => jump(u.ref)}>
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
            <details>
              <summary className={link}>律师核验与修订</summary>
              <form
                className="grid gap-2 mt-2"
                onSubmit={(e) => {
                  e.preventDefault()
                  const f = e.currentTarget
                  void send(
                    'facts/' + r.id + '/decisions',
                    { ...values(f), uses: chooseUses(f), current: active?.id || '' },
                    r.revision,
                  )
                }}
              >
                <textarea className="field" name="statement" required defaultValue={r.statement} />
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
                <input required className="field" name="reason" placeholder="决定理由" />
                <input className="field" required name="scope" placeholder="适用范围" />
                <Button type="submit" tone="primary" disabled={busy}>
                  保存律师决定
                </Button>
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
