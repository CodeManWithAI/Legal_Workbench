import { useMemo, useState } from 'react'
import { api } from './api'
import { Section, Button, Badge, Notice } from './ui'
import { type Sheet, Uses, Refs, options, values } from './Ledger'
import { type Row, stamp, link, card } from './organize'
import { markLabel } from './parsing'
import { hints, identity } from './suggestions'

// 建议只来自本次授权快照。切换命题、引用变更或已经登记后，丢弃旧表单的自动预填。
function useSuggestions(s: Sheet, origin: boolean) {
  const [selected, setSelected] = useState('')
  const granted = origin ? 'confirm_origin' : 'resolve_conflict'
  type Scan = { model: string | null; count: number; truncated: number; pairs: string[][] }
  const [scan, setScan] = useState<Scan & { data: Sheet['data'] }>()
  const [running, setRunning] = useState(false)
  const [failed, setFailed] = useState(false)
  const result = scan?.data === s.data ? scan : undefined
  const usable = s.uses.filter((u) => s.can(u.items, 'edit_split') || s.can(u.items, granted))
  async function checkConflicts() {
    setRunning(true)
    setFailed(false)
    try {
      const answer = await api<Scan>(s.base + '/organization/' + s.url + '/check-conflicts', {
        signal: s.ctx.signal,
        token: s.ctx.user.csrf_token,
        revision: s.p.revision,
        active: true,
        body: { uses: usable.slice(0, 100).map((u) => u.id) },
      })
      setScan({ ...answer, data: s.data })
    } catch {
      setScan(undefined)
      setFailed(true)
    } finally {
      setRunning(false)
    }
  }
  const recommendations = useMemo(() => {
    if (s.p.impact) return []
    const seen = s.rows.filter((r) => r.current && r.kind === (origin ? 'origin' : 'issue'))
    const uses = s.uses.filter((u) => s.can(u.items, 'edit_split') || s.can(u.items, granted))
    return hints(uses, s.refs, s.data, origin, result?.pairs).filter((h) => {
      const items = uses.filter((u) => h.ids.includes(u.id)).flatMap((u) => u.items)
      if (!(s.can(items, 'edit_split') || s.can(items, granted))) return false
      return !seen.some(
        (r) =>
          (origin ? r.dimension === h.dimension : r.issue_type === h.kind) &&
          r.uses?.length === h.ids.length &&
          h.ids.every((id) => r.uses.includes(id)),
      )
    })
  }, [s.data, s.p.id, origin, result])
  const available = recommendations.filter((h) => !s.ignored.includes(identity(h)))
  const hint = available.find((h) => identity(h) === selected)
  const ignored = recommendations.filter((h) => s.ignored.includes(identity(h)))
  const reset = () => setSelected('')
  const skip = (id: string) => {
    if (selected === id) reset()
    s.setIgnored([...s.ignored, id])
  }
  const restore = () => {
    const remove = new Set(ignored.map(identity))
    s.setIgnored(s.ignored.filter((id) => !remove.has(id)))
  }

  const suggestions = (
    <div className="mb-3 grid gap-2">
      {!origin && (
        <>
          <div className="flex flex-wrap items-center gap-3">
            <Button
              tone="primary"
              disabled={
                running || s.busy || !!s.p.impact || new Set(usable.map((u) => u.ref)).size < 2
              }
              onClick={checkConflicts}
            >
              {running ? '正在核查…' : 'AI 一键冲突核查'}
            </Button>
            <small className="text-muted">
              仅本地比对当前命题下的相似陈述，最多 100 处依据，每处前 1000 字。
            </small>
          </div>
          {failed && <Notice>语义核查未完成，请刷新检查依据和权限。仍可手动登记。</Notice>}
          {!running && result && (
            <div role="status">
              <Notice>
                {result.model
                  ? '本地 BGE-M3 已比对 ' +
                    result.count +
                    ' 处依据，匹配 ' +
                    result.pairs.length +
                    ' 对相似原文。' +
                    (result.truncated ? result.truncated + ' 处只取前 1000 字。' : '') +
                    (usable.length > result.count
                      ? '其余 ' + (usable.length - result.count) + ' 处未比对。'
                      : '')
                  : '本地模型忙或不可用，本次仅显示规则建议。'}
                当前有 {available.length} 条待复核建议（含规则）。未提示的内容仍需人工核对。
              </Notice>
            </div>
          )}
        </>
      )}
      <small className="text-muted">
        本地建议 · 仅比较本命题下获准的有效依据。
        {origin
          ? '提议后仍需核实，未核不计入独立来源。'
          : '金额、日期和主体按同一交易编号比对。请人工核对多笔交易与款项口径。'}
      </small>
      {new Set(usable.map((u) => u.ref)).size < 2 ? (
        <small>请先在事实账本中为同一命题关联至少两处有效依据。</small>
      ) : (
        !recommendations.length && <small>暂无新的可比线索，其他关系尚待核实。</small>
      )}
      {available.map((h) => {
        const tag = identity(h)
        return (
          <article key={tag} className={card} aria-label={h.kind + '建议'}>
            <strong>
              {h.kind} · {h.message}
            </strong>
            {h.ids.map((id) => {
              const use = s.uses.find((r) => r.id === id)!
              const ref = s.refs.find((r) => r.id === use.ref)!
              const file = s.data.items.find((d) => d.id === ref.item_id)!
              return (
                <button key={id} className={link + ' text-left'} onClick={() => s.locate(use.ref)}>
                  <span className="block text-xs text-muted">
                    {file.original_name} · {markLabel(ref)} · {use.state}
                  </span>
                  {use.quote} ↗
                </button>
              )
            })}
            {h.path && <small>{h.path}</small>}
            {h.missing && <small>{h.missing}</small>}
            <div className="flex gap-4">
              <button className={link} disabled={s.busy} onClick={() => setSelected(tag)}>
                带入{origin ? '分组' : '问题'}表单
              </button>
              <button className="text-muted" disabled={s.busy} onClick={() => skip(tag)}>
                本次忽略
              </button>
            </div>
          </article>
        )
      })}
      {!!ignored.length && (
        <button className={link} onClick={restore}>
          恢复本次忽略的建议（{ignored.length}）
        </button>
      )}
    </div>
  )
  return { suggestions, hint, reset }
}

const dimensions = { MATERIAL: '材料来源', INFORMATION: '信息来源' }
const steps: Record<string, string[]> = {
  待核查: ['核查中'],
  重新核查: ['核查中'],
  核查中: ['已有解释', '仍存在争议'],
  已有解释: ['仍存在争议', '律师已处理'],
  仍存在争议: ['核查中'],
  律师已处理: ['核查中'],
}

function evidence(s: Sheet, r: Row) {
  return r.uses.map((uid) => {
    const u = s.rows.find((x) => x.id === uid)
    return (
      u && (
        <button key={uid} className={link + ' text-left'} onClick={() => s.locate(u.ref)}>
          {u.direction} · {u.quote} ↗
        </button>
      )
    )
  })
}

export function Origins(s: Sheet) {
  const { rows, refs, p, can, send, url, busy } = s
  const list = rows.filter((r) => r.kind === 'origin')
  const current = list.filter((r) => r.current)
  const { suggestions, hint, reset } = useSuggestions(s, true)
  const canSubmit = can(p.items, 'edit_split') || can(p.items, 'confirm_origin')
  function form(r?: Row) {
    return (
      <form
        className="grid gap-3 mt-3"
        onSubmit={async (e) => {
          e.preventDefault()
          const f = e.currentTarget,
            v = values(f),
            ids = new FormData(f).getAll('uses'),
            scope = [
              ...p.items,
              ...s.uses.filter((u) => ids.includes(u.id)).flatMap((u) => u.items),
            ]
          if (
            await send(
              r ? 'origins/' + r.id + '/decisions' : url + '/origins',
              {
                ...v,
                dimension: r?.dimension || v.dimension,
                uses: ids,
                independent: !!v.independent,
                lawyer: !!r || can(scope, 'confirm_origin'),
              },
              r?.revision || p.revision,
            )
          ) {
            if (!r) reset()
            f.reset()
            f.closest('details')?.removeAttribute('open')
          }
        }}
      >
        {!r && (
          <label>
            来源维度
            <select className="field" name="dimension" defaultValue={hint?.dimension}>
              {Object.entries(dimensions).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </label>
        )}
        <Uses sheet={s} selected={r?.uses || hint?.ids} />
        <label>
          最初记录或消息
          <select className="field" name="origin_key" defaultValue={r?.origin_key}>
            <option value="">未知，待核</option>
            <Refs refs={refs} />
          </select>
        </label>
        <label>
          来源关系
          <select className="field" name="relation" defaultValue={r ? r.relation : hint?.relation}>
            {options(['独立形成', '复制', '截取', '转换', '亲历', '独立记录', '转述', '未知'])}
          </select>
        </label>
        <input
          className="field"
          name="path"
          placeholder="形成或转述路径"
          defaultValue={r ? r.path : hint?.path}
        />
        <input
          className="field"
          name="missing"
          placeholder="缺失信息或待核原因"
          defaultValue={r ? r.missing : hint?.missing}
        />
        <input className="field" name="reason" required placeholder="分组依据" />
        {r && (
          <>
            <select className="field" name="decision">
              {options(['确认', '调整后确认', '驳回', '来源待核'])}
            </select>
            <label>
              <input type="checkbox" name="independent" /> 来源明确且独立，按同一源头去重计数
            </label>
          </>
        )}
        {r && <small>确认前请核验证据用途，指定最初来源和传播路径。不确定时选择来源待核。</small>}
        <Button disabled={busy} tone="primary" type="submit">
          {r ? '提交分组决定' : '提交分组建议'}
        </Button>
      </form>
    )
  }
  return (
    <Section title="来源独立性" sub="核对形成过程和信息出处。来源数量不改变事实判断。">
      <div className="grid grid-cols-2 gap-3 mb-4">
        {Object.entries(dimensions).map(([key, name]) => {
          const groups = current.filter((r) => r.dimension === key)
          const count = new Set(
            groups.filter((r) => r.independent && !r.impact).map((r) => r.origin_key),
          ).size
          return (
            <div className="rounded-lg bg-paper p-4" key={key}>
              <strong className="text-teal">
                {name} · {count}
              </strong>
              <p className="text-muted text-xs mt-2">
                待核或需复核{' '}
                {groups.filter((r) => r.impact || ['待核实', '来源待核'].includes(r.state)).length}{' '}
                组
              </p>
            </div>
          )
        })}
      </div>
      {canSubmit && (
        <>
          {suggestions}
          <details className="mb-3" open={!!hint || undefined} key={hint && identity(hint)}>
            <summary className={link}>＋ 提议来源分组</summary>
            {hint && (
              <button className={link} onClick={reset}>
                清除预填
              </button>
            )}
            {form()}
          </details>
        </>
      )}
      <div className="grid gap-3">
        {current.map((r) => (
          <article className={card} key={r.id}>
            <div>
              <Badge tone={r.impact ? 'amber' : 'neutral'}>
                {dimensions[r.dimension as keyof typeof dimensions]} ·{' '}
                {r.impact ? '需复核' : r.state}
              </Badge>{' '}
              {r.relation}　{r.path}
            </div>
            {evidence(s, r)}
            <small>
              {r.missing} {r.reason} · {stamp(r)}
            </small>
            {r.origin_key && (
              <button className={link + ' text-left'} onClick={() => s.locate(r.origin_key)}>
                回看最初来源 ↗
              </button>
            )}
            {can(r.items, 'confirm_origin') && (
              <details>
                <summary className={link}>审核来源组</summary>
                {form(r)}
              </details>
            )}
            <details>
              <summary className={link}>分组历史</summary>
              {list
                .filter((x) => x.chain === r.chain)
                .map((x) => (
                  <div key={x.id} className="my-2 grid gap-1">
                    {stamp(x)} · {x.state} {x.path} {x.reason}
                    {evidence(s, x)}
                  </div>
                ))}
            </details>
          </article>
        ))}
      </div>
    </Section>
  )
}

export function Issues(s: Sheet) {
  const { rows, p, can, send, url, busy } = s
  const { suggestions, hint, reset } = useSuggestions(s, false)
  const list = rows.filter((r) => r.kind === 'issue')
  return (
    <Section
      title="冲突核查"
      sub="核对两处原文后，可带入表单修改并登记，也可手动新增。由律师决定处理结果。"
    >
      {(can(p.items, 'edit_split') || can(p.items, 'resolve_conflict')) && (
        <>
          {suggestions}
          <details className="mb-4" open={!!hint || undefined} key={hint && identity(hint)}>
            <summary className={link}>＋ 登记待核问题</summary>
            {hint && (
              <button className={link} onClick={reset}>
                清除预填
              </button>
            )}
            <form
              className="grid gap-2 mt-3"
              onSubmit={async (e) => {
                e.preventDefault()
                const f = e.currentTarget
                const ids = new FormData(f).getAll('uses')
                const scope = [
                  ...p.items,
                  ...s.uses.filter((u) => ids.includes(u.id)).flatMap((u) => u.items),
                ]
                if (
                  await send(
                    url + '/issues',
                    {
                      ...values(f),
                      uses: ids,
                      lawyer: can(scope, 'resolve_conflict'),
                    },
                    p.revision,
                  )
                ) {
                  reset()
                  f.reset()
                  f.closest('details')?.removeAttribute('open')
                }
              }}
            >
              <label>
                冲突类型
                <select className="field" name="issue_type" defaultValue={hint?.kind}>
                  {options([
                    '金额',
                    '时间',
                    '主体',
                    '身份',
                    '陈述',
                    '事实',
                    '法律关系',
                    '证据关联',
                  ])}
                </select>
              </label>
              <select name="risk" className="field" aria-label="风险等级">
                {options(['普通', '重大'])}
              </select>
              <input
                className="field"
                name="question"
                defaultValue={hint?.message}
                placeholder="需要核对的问题"
                required
              />
              <input className="field" name="subject" placeholder="涉及对象" />
              <input className="field" name="event" placeholder="时间范围" />
              <Uses sheet={s} selected={hint?.ids || s.uses.map((u) => u.id)} />
              <Button disabled={busy} type="submit">
                登记问题
              </Button>
            </form>
          </details>
        </>
      )}
      <div className="grid gap-3">
        {list
          .filter((r) => r.current)
          .map((r) => (
            <article key={r.id} className={card}>
              <div>
                <Badge tone={r.risk === '重大' ? 'red' : 'amber'}>
                  {r.risk} · {r.issue_type}冲突
                </Badge>
                　<span role="status">{r.state}</span>
              </div>
              <strong>{r.question}</strong>
              {r.impact && <Notice>{r.impact}</Notice>}
              {evidence(s, r)}
              <small>
                {r.subject} {r.event} {r.reason} {r.scope}
              </small>
              {can(r.items, 'resolve_conflict') && (
                <details>
                  <summary className={link}>律师核查处理</summary>
                  <form
                    className="grid gap-2 mt-3"
                    onSubmit={(e) => {
                      e.preventDefault()
                      const f = e.currentTarget
                      void send(
                        'issues/' + r.id + '/decisions',
                        { ...values(f), uses: new FormData(f).getAll('uses') },
                        r.revision,
                      )
                    }}
                  >
                    <Uses sheet={s} selected={r.uses} />
                    <select name="decision" className="field">
                      {options(steps[r.state])}
                    </select>
                    <textarea
                      className="field"
                      name="reason"
                      placeholder="解释、处理意见与依据"
                      required
                    />
                    <input className="field" name="scope" placeholder="适用范围，处理完毕时必填" />
                    <Button disabled={busy} type="submit" tone="primary">
                      记录处理
                    </Button>
                  </form>
                </details>
              )}
              <details>
                <summary className={link}>处理历史</summary>
                {list
                  .filter((x) => x.chain === r.chain)
                  .map((x) => (
                    <p key={x.id}>
                      {stamp(x)} · {x.prior_state ?? x.state} {x.reason} {x.scope}
                    </p>
                  ))}
              </details>
            </article>
          ))}
      </div>
    </Section>
  )
}
