import { useMemo, useState } from 'react'
import type { Props, Row } from './organize'
import { link } from './organize'
import { Button, Notice } from './ui'

export function BatchFacts({ data, busy, send, locate }: Props) {
  const [open, setOpen] = useState(false)
  const [excluded, setExcluded] = useState(new Set<string>())
  const [checked, setChecked] = useState(false)
  const [reason, setReason] = useState('')
  const [scope, setScope] = useState('')
  const [saving, setSaving] = useState(false)
  const { records, eligible, skipped } = useMemo(() => {
    const records = new Map(data.records.map(r => [r.id, r]))
    const eligible: Row[] = [], skipped: Row[] = []
    for (const r of data.records) {
      if (r.kind !== 'fact' || !r.current || r.validity === '已被替代') continue
      if (data.fact_checks?.[r.id] === '') eligible.push(r)
      else skipped.push(r)
    }
    return { records, eligible, skipped }
  }, [data])
  if (!data.manager || !data.fact_checks || !eligible.length && !skipped.length) return null
  const selected = eligible.filter(r => !excluded.has(r.id))
  const locked = busy || saving
  function exclude(ids: Set<string>) {
    setExcluded(ids)
    setChecked(false)
  }
  function close() {
    setOpen(false)
    exclude(new Set())
    setReason('')
    setScope('')
  }
  async function confirm() {
    if (locked || !checked || !selected.length || !reason.trim() || !scope.trim()) return
    setSaving(true)
    try {
      const saved = await send('facts/confirm-all', {
        version: data.version,
        facts: selected.map(r => ({ id: r.id, revision: r.revision })),
        reason: reason.trim(), scope: scope.trim(), verify_uses: true,
      })
      if (saved) close()
    } finally {
      setSaving(false)
    }
  }
  return (
    <div className="mt-4 grid min-w-0 gap-3 border-t border-line pt-4">
      <div className="flex flex-wrap items-center gap-3">
        {!open && <Button tone="primary" disabled={locked || !eligible.length}
          onClick={() => setOpen(true)}>一键确认全部事实</Button>}
        <strong>全案可批量确认 {eligible.length} 条</strong>
        <span className="text-muted">不纳入 {skipped.length} 条</span>
      </div>
      {skipped.length > 0 && (
        <details className="text-sm">
          <summary className={link}>查看不纳入的事实和原因</summary>
          <ul className="mt-2 grid max-h-44 gap-2 overflow-auto">
            {skipped.map(r => <li key={r.id}>
              <b>{data.fact_checks?.[r.id]}</b> · {r.statement}
            </li>)}
          </ul>
        </details>
      )}
      {open && (
        <fieldset disabled={locked} className="grid min-w-0 gap-3 rounded-xl border border-line bg-paper p-3">
          <Notice>本次覆盖全案已保存的事实，包含筛选之外的记录。请核对表述、原文和正反用途，取消勾选需单独审改的事实。确认后将作为工作前提。</Notice>
          <div className="flex flex-wrap items-center gap-3">
            <strong>已选 {selected.length} / {eligible.length} 条</strong>
            <button type="button" className={link} onClick={() => exclude(new Set())}>全选可确认项</button>
            <button type="button" className={link} onClick={() => exclude(new Set(eligible.map(r => r.id)))}>清空选择</button>
          </div>
          <ol aria-label="批量确认预览" className="grid max-h-80 gap-2 overflow-auto">
            {eligible.map((r, i) => {
              const prop = records.get(r.prop)
              return <li key={r.id} className="grid min-w-0 gap-1 rounded-lg bg-white p-3">
                <label className="flex items-start gap-2 font-medium">
                  <input className="mt-1" type="checkbox" checked={!excluded.has(r.id)}
                    onChange={e => {
                      const next = new Set(excluded)
                      if (e.target.checked) next.delete(r.id)
                      else next.add(r.id)
                      exclude(next)
                    }} />
                  <span>{i + 1}. {r.statement}{r.amount && ' · ¥ ' + r.amount}</span>
                </label>
                {prop?.origin?.gap && <p className="text-sm text-rust">{prop.origin.gap}</p>}
                {r.uses.map(id => {
                  const u = records.get(id)!
                  return <button key={id} type="button" className={link + ' text-left text-sm'}
                    onClick={() => locate(u.ref)}>{u.direction} · {u.purpose} · {u.quote} ↗</button>
                })}
              </li>
            })}
          </ol>
          <div className="grid min-w-0 gap-3 sm:grid-cols-2">
            <label>共同决定理由<input className="field" value={reason} required maxLength={500}
              onChange={e => setReason(e.target.value)} /></label>
            <label>共同适用范围<input className="field" value={scope} required maxLength={500}
              onChange={e => setScope(e.target.value)} /></label>
          </div>
          <label className="flex items-start gap-2">
            <input className="mt-1" type="checkbox" checked={checked} disabled={!selected.length}
              onChange={e => setChecked(e.target.checked)} />
            我已核对所选事实及原文，同意同时核验所列依据的用途和方向。
          </label>
          <div className="flex flex-wrap items-center gap-3">
            <Button tone="primary" disabled={!checked || !selected.length || !reason.trim() || !scope.trim()}
              onClick={confirm}>{saving ? '正在确认，请稍候…' : '确认所选 ' + selected.length + ' 条事实'}</Button>
            <Button onClick={close}>取消批量确认</Button>
          </div>
        </fieldset>
      )}
    </div>
  )
}
