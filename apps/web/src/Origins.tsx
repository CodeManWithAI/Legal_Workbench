import { Section, Button, Badge, Notice } from './ui'
import { type Sheet, Uses, Refs, options, values } from './Ledger'
import { type Row, stamp, link, card } from './organize'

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
  const { rows, refs, p, can, send, url, busy, data } = s
  const list = rows.filter((r) => r.kind === 'origin')
  const current = list.filter((r) => r.current)
  const canSubmit = data.actions.includes('edit_split') || data.actions.includes('confirm_origin')
  function form(r?: Row) {
    return (
      <form
        className="grid gap-3 mt-3"
        onSubmit={async (e) => {
          e.preventDefault()
          const f = e.currentTarget,
            v = values(f)
          if (
            await send(
              r ? 'origins/' + r.id + '/decisions' : url + '/origins',
              {
                ...v,
                dimension: r?.dimension || v.dimension,
                uses: new FormData(f).getAll('uses'),
                independent: !!v.independent,
                lawyer: !!r || can(p.items, 'confirm_origin'),
              },
              r?.revision || p.revision,
            )
          ) {
            f.reset()
            f.closest('details')?.removeAttribute('open')
          }
        }}
      >
        {!r && (
          <label>
            来源维度
            <select className="field" name="dimension">
              {Object.entries(dimensions).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </label>
        )}
        <Uses sheet={s} selected={r?.uses} />
        <label>
          最初记录或消息
          <select className="field" name="origin_key" defaultValue={r?.origin_key}>
            <option value="">未知，待核</option>
            <Refs refs={refs} />
          </select>
        </label>
        <label>
          来源关系
          <select className="field" name="relation" defaultValue={r?.relation}>
            {options(['独立形成', '复制', '截取', '转换', '亲历', '独立记录', '转述', '未知'])}
          </select>
        </label>
        <input className="field" name="path" placeholder="形成或转述路径" defaultValue={r?.path} />
        <input
          className="field"
          name="missing"
          placeholder="缺失信息或待核原因"
          defaultValue={r?.missing}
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
        <details className="mb-3">
          <summary className={link}>＋ 提议来源分组</summary>
          {form()}
        </details>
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
  const { rows, p, can, send, url, busy, data } = s
  const list = rows.filter((r) => r.kind === 'issue')
  return (
    <Section title="冲突核查" sub="差额、转述或不同解释需要核对。此处只记录人工问题和处理意见。">
      {(data.actions.includes('edit_split') || data.actions.includes('resolve_conflict')) && (
        <details className="mb-4">
          <summary className={link}>＋ 登记待核问题</summary>
          <form
            className="grid gap-2 mt-3"
            onSubmit={async (e) => {
              e.preventDefault()
              const f = e.currentTarget
              if (
                await send(
                  url + '/issues',
                  {
                    ...values(f),
                    uses: new FormData(f).getAll('uses'),
                    lawyer: can(p.items, 'resolve_conflict'),
                  },
                  p.revision,
                )
              ) {
                f.reset()
                f.closest('details')?.removeAttribute('open')
              }
            }}
          >
            <label>
              冲突类型
              <select className="field" name="issue_type">
                {options(['金额', '时间', '主体', '身份', '陈述', '事实', '法律关系', '证据关联'])}
              </select>
            </label>
            <select name="risk" className="field" aria-label="风险等级">
              {options(['普通', '重大'])}
            </select>
            <input className="field" name="question" placeholder="需要核对的问题" required />
            <input className="field" name="subject" placeholder="涉及对象" />
            <input className="field" name="event" placeholder="时间范围" />
            <Uses sheet={s} selected={s.uses.map((u) => u.id)} />
            <Button disabled={busy} type="submit">
              登记问题
            </Button>
          </form>
        </details>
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
