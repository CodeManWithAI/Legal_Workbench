import type { FormEvent } from 'react'
import { Field } from './Controls'
import { Button, Notice } from './ui'
import { client, clientLabels, labels, path, type Client, type Draft, type Path } from './useStrategy'
import type { Anchor } from './useArguments'

const toggle = (xs: string[], s: string) => xs.includes(s) ? xs.filter(x => x !== s) : [...xs, s]
const box = 'grid min-w-0 gap-3 rounded-lg border border-line p-4'
const keys = <T extends object>(obj: T) => Object.keys(obj) as Array<keyof T>

export function StrategyEditor({ draft, change, sources, preview, busy }: {
  draft: Draft; change: (d: Draft) => void; sources: Anchor[]; preview: () => void; busy: boolean
}) {
  const { clients, paths } = draft
  function update(old: Client, patch: Partial<Client>) {
    const next = { ...old, confirmed: false, ...patch }
    change({
      clients: clients.map(c => c === old ? next : c),
      paths: paths.map(p => ({ ...p, conflicts: p.conflicts.map(n => n === old.name ? next.name : n) })),
    })
  }
  const edit = (p: Path, patch: Partial<Path>) => change({ clients, paths: paths.map(x => x === p ? { ...p, ...patch } : x) })
  function submit(e: FormEvent) {
    e.preventDefault()
    preview()
  }
  return <form onSubmit={submit}>
    <fieldset disabled={busy} className="grid min-w-0 gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-bold">01　确认委托目标</h3>
        <Button disabled={clients.length >= 12} onClick={() => change({ paths, clients: [...clients, client()] })}>添加委托人</Button>
      </div>
      {clients.map((c, i) => <div key={i} className={box + ' md:grid-cols-2'}>
        {keys(clientLabels).map(k => <Field key={k} label={clientLabels[k]}>
          <input className="field" required={k !== 'preference'} maxLength={500} value={c[k]}
            onChange={e => update(c, { [k]: e.target.value })} />
        </Field>)}
        <label><input type="checkbox" checked={c.confirmed} onChange={e => update(c, { confirmed: e.target.checked })} /> 已与委托人确认目标和约束</label>
        {clients.length > 1 && <Button onClick={() => change({
          clients: clients.filter(x => x !== c), paths: paths.map(p => ({ ...p, conflicts: p.conflicts.filter(n => n !== c.name) })),
        })}>移除此委托人</Button>}
      </div>)}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-bold">02　拟定行动路径</h3>
        <Button disabled={paths.length >= 6} onClick={() => change({ clients, paths: [...paths, path('备选方案 ' + paths.length)] })}>添加备选方案</Button>
      </div>
      <Notice>可以只保留一条有依据的路径。用时、费用、估算依据和关键缺口可留空。填入关键缺口的方案须先补强。</Notice>
      {paths.map((p, i) => <div className={box} key={p.key}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <strong>路径 {i + 1}　{p.name}</strong>
          {paths.length > 1 && <Button onClick={() => change({ clients, paths: paths.filter(x => x !== p) })}>移除此路径</Button>}
        </div>
        <div className="grid min-w-0 gap-3 md:grid-cols-2">
          {keys(labels).map(k => <Field key={k} label={labels[k]}>
            <input className="field" value={p[k]} required={!['time', 'cost', 'estimate', 'missing'].includes(k)}
              maxLength={k === 'name' ? 80 : 1000} onChange={e => edit(p, { [k]: e.target.value })} />
          </Field>)}
        </div>
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <b>本路径无法满足的约束</b>
          {clients.map((c, j) => <label key={j}><input type="checkbox" disabled={!c.name.trim()} checked={p.conflicts.includes(c.name)}
            onChange={() => edit(p, { conflicts: toggle(p.conflicts, c.name) })}/> {c.name || '委托人 ' + (j + 1)} · {c.limits || '待填写'}</label>)}
        </div>
        <div className="grid min-w-0 gap-2">
          <strong>关联依据</strong>
          {sources.map(a => <div key={a.alias} className="flex flex-wrap items-center gap-2 rounded-md bg-paper p-2 text-sm">
            <button type="button" className="font-bold text-teal underline" onClick={() => document.getElementById('source-' + a.alias)?.focus()}>{a.alias}</button>
            <span className="min-w-0 flex-1 truncate" title={a.text}>{a.text}</span>
            <select className="rounded border border-line bg-white p-1" aria-label={p.name + ' ' + a.alias + ' 证明方向'}
              value={p.support.includes(a.alias) ? 'support' : p.counter.includes(a.alias) ? 'counter' : ''}
              onChange={e => {
                const refs = (kind: 'support' | 'counter') => [...p[kind].filter(x => x !== a.alias), ...(e.target.value === kind ? [a.alias] : [])]
                edit(p, { support: refs('support'), counter: refs('counter') })
              }}>
              <option value="">未关联</option><option value="support">支持</option><option value="counter">反向</option>
            </select>
          </div>)}
        </div>
      </div>)}
      <div><Button type="submit" tone="primary" disabled={busy}>预览策略比较</Button></div>
    </fieldset>
  </form>
}
