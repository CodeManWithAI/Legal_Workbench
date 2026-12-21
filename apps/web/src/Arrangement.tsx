import { useState } from 'react'
import { Badge, Button, Section, Notice } from './ui'
import { card, link, stamp, type Group, type Props, type Row } from './organize'
import { markLabel, sourceName } from './parsing'

function blank(): Group {
  return { title: '', category: '', tags: '', units: [] }
}

export function Drafts({ data, can, go, send, busy }: Props) {
  const [groups, setGroups] = useState<Group[]>([blank()])
  const [id, setId] = useState('')
  const [reason, why] = useState('')
  const drafts = data.records.filter((r) => r.topic === '拆分')
  const current = drafts.find((r) => r.id === id)
  const units = data.records.filter((r) => r.kind === 'unit' && r.current && !r.impact)
  const approved = new Set(
    data.records
      .filter((r) => r.kind === 'material' && r.current && !r.impact)
      .flatMap((r) => r.units),
  )
  function load(d?: Row) {
    setId(d?.id || '')
    setGroups(d?.groups || [blank()])
    why('')
  }
  function edit(n: number, change: Partial<Group>) {
    setGroups(groups.map((g, i) => (i === n ? { ...g, ...change } : g)))
  }
  function up(n: number, j: number) {
    const list = [...groups[n].units]
    list.splice(j - 1, 0, ...list.splice(j, 1))
    edit(n, { units: list })
  }
  const ok = groups.length > 0 && groups.every((g) => g.title.trim() && g.units.length)
  const scope = [
    ...new Set(
      groups.flatMap((g) => g.units).flatMap((k) => units.find((r) => r.id === k)?.items || []),
    ),
  ]
  const editable = can(scope, 'edit_split')
  const decide = current?.state === '待确认' && can([...current.items, ...scope], 'confirm_split')
  async function submit(sendForReview: boolean) {
    const result = await send(
      current ? 'drafts/' + id + '/revisions' : 'drafts',
      { groups, submit: sendForReview, reason },
      current?.revision,
    )
    if (result) load()
  }
  async function approve(decision: string) {
    if (await send('drafts/' + id + '/decisions', { decision, reason, groups }, current?.revision))
      load()
  }
  return (
    <div className="grid gap-4 lg:grid-cols-[1fr_2fr] items-start">
      <Section title="拆分与归并" sub="每组生成一个逻辑条目，原始文件保持只读。">
        <Button onClick={() => load()}>新建草稿</Button>
        <div className="grid gap-3 mt-3">
          {drafts
            .filter((d) => d.current)
            .map((d) => (
              <article key={d.id} className={card}>
                <Badge tone={d.impact ? 'amber' : d.state === '已确认' ? 'green' : 'neutral'}>
                  {d.impact || d.state}
                </Badge>
                <strong>{d.groups.map((g) => g.title).join('、')}</strong>
                <small>{stamp(d)}</small>
                {d.state !== '已确认' && !d.impact && (
                  <button className={link} onClick={() => load(d)}>
                    打开草稿
                  </button>
                )}
                <details>
                  <summary className={link}>修订历史</summary>
                  {drafts
                    .filter((p) => p.chain === d.chain)
                    .map((p) => (
                      <div className="mt-2 text-sm" key={p.id}>
                        {stamp(p)} · {p.state} {p.reason}
                        {p.groups.map((g, j) => (
                          <p key={j}>
                            {g.title} ·{' '}
                            {g.units.map((uid) => {
                              const u = data.records.find((r) => r.id === uid)
                              return (
                                u && (
                                  <button
                                    key={uid}
                                    className={link + ' mr-2'}
                                    onClick={() => go(u.items[0], u)}
                                  >
                                    {markLabel(u)}
                                  </button>
                                )
                              )
                            })}
                          </p>
                        ))}
                      </div>
                    ))}
                </details>
              </article>
            ))}
        </div>
      </Section>
      <Section
        title={current ? '复核草稿 · v' + current.revision : '编排证据片段'}
        sub="一份文件拆分时新增多组。多张截图归并时在同一组按顺序添加。"
      >
        {!units.length ? (
          <Notice>请先在原始文件视图标注原文。</Notice>
        ) : (
          <div className="grid gap-4">
            {groups.map((g, n) => (
              <div className={card} key={n}>
                <div className="flex justify-between">
                  <strong>证据 {n + 1}</strong>
                  {groups.length > 1 && (
                    <button
                      className={link}
                      onClick={() => setGroups(groups.filter((_, i) => n !== i))}
                    >
                      移除本组
                    </button>
                  )}
                </div>
                <input
                  className="field"
                  aria-label={'证据名称 ' + (n + 1)}
                  placeholder="条目名称"
                  value={g.title}
                  onChange={(e) => edit(n, { title: e.target.value })}
                />
                <div className="flex gap-2">
                  <input
                    className="field min-w-0"
                    placeholder="证据分类"
                    value={g.category}
                    onChange={(e) => edit(n, { category: e.target.value })}
                  />
                  <input
                    className="field min-w-0"
                    placeholder="标签，以逗号分隔"
                    value={g.tags}
                    onChange={(e) => edit(n, { tags: e.target.value })}
                  />
                </div>
                <select
                  className="field min-w-0"
                  aria-label={'添加片段 ' + (n + 1)}
                  value=""
                  onChange={(e) => edit(n, { units: [...g.units, e.target.value] })}
                >
                  <option value="" disabled>
                    选择原文片段…
                  </option>
                  {units
                    .filter((r) => !g.units.includes(r.id))
                    .map((r) => (
                      <option key={r.id} value={r.id}>
                        {data.items.find((i) => i.id === r.items[0])?.original_name} ·{' '}
                        {markLabel(r)}　{r.quote.slice(0, 22)}
                      </option>
                    ))}
                </select>
                {g.units.map((k, j) => {
                  const u = units.find((x) => x.id === k)
                  return (
                    <div key={k} className="grid gap-2 border-t border-line pt-3">
                      <div className="flex gap-3 flex-wrap">
                        <strong>{j + 1}.</strong>
                        <Badge tone={approved.has(k) ? 'green' : 'amber'}>
                          {approved.has(k) ? '已纳入' : '待核验'}
                        </Badge>
                        {u && (
                          <button className={link} onClick={() => go(u.items[0], u)}>
                            回看原页
                          </button>
                        )}
                        {j > 0 && (
                          <button className={link} onClick={() => up(n, j)}>
                            上移
                          </button>
                        )}
                        <button
                          className="text-rust ml-auto"
                          onClick={() => edit(n, { units: g.units.filter((v) => v !== k) })}
                        >
                          移除
                        </button>
                      </div>
                      {u ? (
                        <>
                          <p className="whitespace-pre-wrap">{u.quote}</p>
                          <small>
                            {u.context} {u.overlap ? '重叠待核' : ''} {u.gap}
                          </small>
                        </>
                      ) : (
                        '片段已变化，请重新选择'
                      )}
                    </div>
                  )
                })}
              </div>
            ))}
            <button className={link + ' text-left'} onClick={() => setGroups([...groups, blank()])}>
              ＋ 新增一组
            </button>
            <input
              className="field"
              placeholder="整理说明或决定依据"
              value={reason}
              onChange={(e) => why(e.target.value)}
            />
            <div className="flex flex-wrap gap-2">
              {editable && data.actions.includes('edit_split') && (
                <>
                  <Button disabled={busy || !ok} onClick={() => submit(false)}>
                    保存草稿
                  </Button>
                  <Button disabled={busy || !ok} onClick={() => submit(true)}>
                    提交复核
                  </Button>
                </>
              )}
              {decide && (
                <>
                  {['暂不拆分', '退回', '已确认'].map((v) => (
                    <Button
                      key={v}
                      disabled={
                        busy ||
                        !reason.trim() ||
                        !ok ||
                        (v === '已确认' &&
                          groups.some((g) => g.units.some((k) => !approved.has(k))))
                      }
                      tone={v === '已确认' ? 'primary' : 'plain'}
                      onClick={() => approve(v)}
                    >
                      {v === '已确认' ? '确认生成条目' : v}
                    </Button>
                  ))}
                </>
              )}
            </div>
            {decide && <small>填写决定依据。只有选中片段全部纳入后才可生成条目。</small>}
          </div>
        )}
      </Section>
    </div>
  )
}

export function Entries({ list, data, can, locate, send, busy }: Props & { list: Row[] }) {
  const old = data.records.filter((r) => r.kind === 'entry' && !r.current)
  function content(e: Row) {
    return (
      <article key={e.id} className={card}>
        <div className="flex flex-wrap items-center gap-3">
          <strong>{e.title}</strong>
          <Badge tone={!e.current || e.impact ? 'amber' : 'green'}>
            {!e.current ? '历史版本' : e.impact ? '需复核' : '已确认'}
          </Badge>
          {e.category} {e.tags}
        </div>
        <small>
          {stamp(e)}　{e.impact}
        </small>
        {e.parts.map((p, i) => (
          <div className="border-l-2 border-teal pl-3" key={p.id}>
            <p className="whitespace-pre-wrap">{p.quote}</p>
            <div className="flex flex-wrap gap-2 text-sm text-muted">
              <span>{sourceName(p.source)}</span>
              {!!p.order && <span>消息 {p.order}</span>}
              {p.context && <span>{p.context}</span>}
              {p.overlap && <Badge tone="amber">人工标记重叠或相似</Badge>}
              {p.gap && <span className="text-rust">待补 · {p.gap}</span>}
            </div>
            <button className={link} onClick={() => locate(p.id)}>
              {i + 1} · {data.items.find((d) => d.id === p.item_id)?.original_name} · {markLabel(p)}
              ↗
            </button>
          </div>
        ))}
        {e.current && can(e.items, 'confirm_split') && (
          <details>
            <summary className="text-rust">撤销逻辑拆分</summary>
            <form
              className="flex mt-2 gap-2"
              onSubmit={(ev) => {
                ev.preventDefault()
                void send(
                  'entries/' + e.id + '/withdrawals',
                  { reason: new FormData(ev.currentTarget).get('reason') },
                  e.revision,
                )
              }}
            >
              <input
                className="field min-w-0 flex-1"
                name="reason"
                placeholder="撤销原因"
                required
              />
              <Button type="submit" disabled={busy}>
                确认撤销
              </Button>
            </form>
          </details>
        )}
        {!e.current && <small>{data.records.find((n) => n.previous === e.id)?.reason}</small>}
      </article>
    )
  }
  return (
    <div className="grid gap-4">
      {list.map(content)}
      {!!old.length && (
        <details>
          <summary className={link}>已撤销的历史版本 · {old.length}</summary>
          {old.map(content)}
        </details>
      )}
    </div>
  )
}
