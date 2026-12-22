import { Directory } from './Directory'
import { useState } from 'react'
import { Badge, Button, Section, Notice } from './ui'
import { card, link, stamp, type Group, type Props, type Row } from './organize'
import { markLabel, sourceName } from './parsing'

function blank(): Group {
  return { title: '', category: '', tags: '', units: [] }
}

export function Drafts({
  data,
  can,
  go,
  send,
  busy,
  seed,
  done,
  ctx,
  base,
  focus,
  reload,
  lost,
}: Props & {
  focus: string
  reload: () => Promise<void>
  lost: () => void
  seed?: import('./Workflow').ArrangementSeed
  done: (item: string) => void
}) {
  const [groups, setGroups] = useState<Group[]>(seed?.groups || [blank()])
  const [prior, setPrior] = useState<Group[][]>([])
  const [id, setId] = useState(seed?.draft || '')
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
    setPrior([])
    setId(d?.id || '')
    setGroups(d?.groups || [blank()])
    why('')
  }
  function rearrange(next: Group[]) {
    setPrior([...prior.slice(-9), groups])
    setGroups(next)
  }
  function edit(n: number, change: Partial<Group>) {
    const next = groups.map((g, i) => (i === n ? { ...g, ...change } : g))
    if (change.units) rearrange(next)
    else setGroups(next)
  }
  function split(n: number, j: number) {
    const g = groups[n]
    rearrange([
      ...groups.slice(0, n),
      { ...g, units: g.units.slice(0, j) },
      { ...g, title: g.title.slice(0, 156) + '（续）', units: g.units.slice(j) },
      ...groups.slice(n + 1),
    ])
  }
  function merge(n: number) {
    const g = groups[n - 1]
    rearrange([
      ...groups.slice(0, n - 1),
      { ...g, units: [...new Set([...g.units, ...groups[n].units])] },
      ...groups.slice(n + 1),
    ])
  }
  function undo() {
    setGroups(prior[prior.length - 1])
    setPrior(prior.slice(0, -1))
  }
  function up(n: number, j: number) {
    const list = [...groups[n].units]
    list.splice(j - 1, 0, ...list.splice(j, 1))
    edit(n, { units: list })
  }
  const overflow = groups.length > 50 || groups.some((g) => g.units.length > 100)
  const stale = !!id && (!current?.current || !!current.impact)
  const ok =
    !stale &&
    !overflow &&
    groups.length > 0 &&
    groups.every(
      (g) =>
        g.title.trim() && g.units.length && g.units.every((id) => units.some((u) => u.id === id)),
    )
  const scope = [
    ...new Set(
      groups.flatMap((g) => g.units).flatMap((k) => units.find((r) => r.id === k)?.items || []),
    ),
  ]
  const allItems = [...(current?.items || []), ...scope]
  const editable = can(allItems, 'edit_split')
  const direct =
    data.manager &&
    editable &&
    current?.state !== '待确认' &&
    data.actions.includes('confirm_split') &&
    can(allItems, 'confirm_split')
  const outstanding = groups.reduce((n, g) => n + g.units.filter((k) => !approved.has(k)).length, 0)
  async function confirmDirect() {
    const result = await send(
      'drafts/confirm',
      { groups, reason: reason.trim(), draft_id: current?.id },
      current?.revision,
    )
    if (result) {
      load()
      done('')
    }
  }
  const decide = current?.state === '待确认' && can([...current.items, ...scope], 'confirm_split')
  async function submit(sendForReview: boolean) {
    const result = await send(
      current ? 'drafts/' + id + '/revisions' : 'drafts',
      { groups, submit: sendForReview, reason },
      current?.revision,
    )
    if (result) {
      setId(result)
      setPrior([])
      why('')
    }
  }
  async function approve(decision: string) {
    if (
      await send('drafts/' + id + '/decisions', { decision, reason, groups }, current?.revision)
    ) {
      load()
      if (decision === '已确认' && (seed || groups.some((g) => g.summary !== undefined)))
        done(seed?.item || '')
    }
  }
  return (
    <div className="grid gap-4">
      <Directory
        {...{ ctx, base, data, busy, can, go, focus, reload, lost }}
        blocked={!!id}
        existing={groups}
        apply={(incoming) => {
          const existing = groups.filter(
            (g) => g.units.length || g.title || g.category || g.tags || g.summary || g.purpose,
          )
          rearrange([...existing, ...incoming])
        }}
      />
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
              {overflow && (
                <Notice>
                  单组最多 100 处原文，单稿最多 50
                  组。已保留全部选择。请在需要分开的位置选择「从此处分组」，或调整分组后另存。
                </Notice>
              )}
              {stale && <Notice>草稿已失效，请重新打开最新版本核对。</Notice>}
              {prior.length > 0 && (
                <button className={link + ' text-left'} onClick={undo}>
                  撤销上次编排调整（恢复调整前的草稿）
                </button>
              )}
              {seed && (
                <div className="text-sm text-muted">
                  共 {groups.length} 组 · {groups.reduce((n, g) => n + g.units.length, 0)}{' '}
                  处原文。请核对分组依据，未选内容不会加入。
                </div>
              )}
              {groups.map((g, n) => (
                <div className={card} key={n}>
                  <div className="flex justify-between">
                    <strong>证据 {n + 1}</strong>
                    <small>{g.units.length} / 100 处原文</small>
                    {n > 0 && (
                      <button
                        className={link}
                        title="沿用上一组的名称、分类和标签，相同原文仅保留一次"
                        onClick={() => merge(n)}
                      >
                        并入上一组
                      </button>
                    )}
                    {groups.length > 1 && (
                      <button
                        className={link}
                        onClick={() => rearrange(groups.filter((_, i) => n !== i))}
                      >
                        移除本组
                      </button>
                    )}
                  </div>
                  <input
                    className="field"
                    aria-label={'证据名称 ' + (n + 1)}
                    maxLength={160}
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
                  {(g.summary !== undefined || g.purpose !== undefined) && (
                    <div className="grid gap-2">
                      <label>
                        内容摘要
                        <textarea
                          className="field"
                          maxLength={500}
                          value={g.summary || ''}
                          onChange={(e) => edit(n, { summary: e.target.value })}
                        />
                      </label>
                      <label>
                        拟证明事项
                        <textarea
                          className="field"
                          maxLength={500}
                          value={g.purpose || ''}
                          onChange={(e) => edit(n, { purpose: e.target.value })}
                        />
                      </label>
                    </div>
                  )}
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
                  {seed && g.units.length > 0 && (
                    <DraftSummary
                      selected={g.units.flatMap((uid) => units.filter((u) => u.id === uid))}
                    />
                  )}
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
                            <button className={link} onClick={() => split(n, j)}>
                              从此处分组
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
              <button
                className={link + ' text-left'}
                onClick={() => rearrange([...groups, blank()])}
              >
                ＋ 新增一组
              </button>
              <input
                className="field"
                maxLength={500}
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
                    {direct ? (
                      <Button
                        tone="primary"
                        disabled={busy || !ok || outstanding > 0}
                        onClick={confirmDirect}
                      >
                        确认生成证据条目
                      </Button>
                    ) : (
                      !decide && (
                        <Button tone="primary" disabled={busy || !ok} onClick={() => submit(true)}>
                          提交律师复核
                        </Button>
                      )
                    )}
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
              {direct && (
                <small role="status">
                  {outstanding
                    ? '还有 ' + outstanding + ' 处原文待核验，请先核验并纳入。'
                    : !ok
                      ? '请为每组填写证据名称并选择有效原文。'
                      : '说明选填。确认后将生成 ' + groups.length + ' 条正式证据，无需再提交复核。'}
                </small>
              )}
              {decide && <small>填写决定依据。只有选中片段全部纳入后才可生成条目。</small>}
            </div>
          )}
        </Section>
      </div>
    </div>
  )
}

function DraftSummary({ selected }: { selected: Row[] }) {
  const text = selected.map((u) => u.quote).join('')
  const scope = /如果|若|条件|通过后/.test(text)
    ? '核对约定内容、履行条件和是否满足条件'
    : /听说|转述|他说|她说/.test(text)
      ? '核对原始陈述和转述路径'
      : /未付|没付|尚未|否认/.test(text)
        ? '核对否定表述所指事项及履行情况'
        : /承诺|下周|下月|保证/.test(text)
          ? '核对承诺内容、时间和履行情况'
          : /付款|收款|借款|转账/.test(text)
            ? '核对款项性质、金额及支付凭证'
            : '核对原文记载的事项及其出处'
  return (
    <div className="text-sm rounded-lg bg-paper p-3 grid gap-1">
      <p>
        摘要摘录　{text.slice(0, 120)}
        {text.length > 120 && '…'}
      </p>
      <p>拟证明事项建议　{scope}</p>
      <small className="text-muted">
        本地规则 · 摘录来自本组所选原文。请逐处回看依据，未知主体及归属待核。
      </small>
    </div>
  )
}

export function Entries({
  list,
  data,
  can,
  locate,
  send,
  busy,
  propose,
  detailed,
}: Props & { detailed: boolean; list: Row[]; propose: (id: string) => void }) {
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
        {e.summary && <p>内容摘要 · {e.summary}</p>}
        {e.purpose && <p>拟证明事项 · {e.purpose}</p>}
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
            {e.current &&
              !e.impact &&
              e.state === '已确认' &&
              e.items.every((i) => can([i], 'edit_split') || can([i], 'verify_fact')) && (
                <button className={link + ' text-sm ml-3'} onClick={() => propose(p.id)}>
                  用本段建立命题
                </button>
              )}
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
      {detailed
        ? list.map(content)
        : list.map((e, i) => (
            <details key={e.id} className="border-b border-line pb-3">
              <summary className="cursor-pointer text-teal">
                <span className="inline-grid w-[93%] gap-2 align-middle items-center md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_6rem_5rem]">
                  <strong className="break-words">
                    {i + 1}　{e.title}
                  </strong>
                  <span className="text-sm text-muted break-words">
                    {e.purpose || e.category || '暂未填写证明目的'}
                  </span>
                  <span className="text-sm text-muted">{e.parts.length} 处原文</span>
                  <span>
                    <Badge tone={e.impact ? 'amber' : 'green'}>
                      {e.impact ? '需复核' : '已确认'}
                    </Badge>
                  </span>
                </span>
              </summary>
              <div className="mt-3">{content(e)}</div>
            </details>
          ))}
      {!!old.length && (
        <details>
          <summary className={link}>已撤销的历史版本 · {old.length}</summary>
          {old.map(content)}
        </details>
      )}
    </div>
  )
}
