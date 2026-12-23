import { useEffect, useRef, useState } from 'react'
import { api, Failure } from './api'
import { Badge, Button, Empty, Notice, Section } from './ui'
import { EvidenceSources, type EvidenceProps, type Source } from './EvidenceSources'

const kinds = {
  material: '证据材料', person: '人物与主体', amount: '金额', event: '事件', fact: '事实',
}
type Vertex = { id: string; kind: keyof typeof kinds; label: string }
type Edge = {
  id: string; from: string; to: string; label: string
  state: 'formal' | 'candidate'; sources: string[]
}
type Graph = {
  nodes: Vertex[]; edges: Edge[]; paths: string[][]; sources: Source[]
  engine: 'local' | 'neo4j'; warning: string | null; version: string
  eligible: number; omitted: number
}
const other = (edge: Edge, vertex: string) => edge.from === vertex ? edge.to : edge.from
const linked = (edge: Edge, vertex: string) => vertex === edge.from || vertex === edge.to

function Branches({ graph, center, focus, workspace }: {
  graph: Graph; center: Vertex; focus: (id: string) => void; workspace: EvidenceProps
}) {
  const [mode, setMode] = useState('direct')
  const [index, select] = useState(0)
  const vertices = new Map(graph.nodes.map(n => [n.id, n]))
  const relations = new Map(graph.edges.map(e => [e.id, e]))
  const direct = graph.edges.filter(e => linked(e, center.id))
  const pending = direct.filter(e => e.state === 'candidate')
  const routes = graph.paths.map(pair => pair.map(id => relations.get(id)!))
    .map(([a, b]) => a && linked(a, center.id) ? [a, b] : [b, a])
    .filter(([first, second]) => first && second && linked(first, center.id) &&
      linked(second, other(first, center.id)))
  const rows = mode === 'paths' ? routes : (mode === 'pending' ? pending : direct).map(e => [e])
  const start = Math.floor(index / 6) * 6
  const current = rows[index]
  const modes: [string, string, number][] = [
    ['direct', '直接关联', direct.length], ['pending', '待核关系', pending.length],
  ]
  if (graph.engine === 'neo4j') modes.push(['paths', '两跳路径', routes.length])

  return (
    <div className="grid min-w-0 items-start gap-4 xl:grid-cols-[minmax(0,1.6fr)_minmax(320px,1fr)]">
      <Section title="关联图" sub="选中连线查看原文。虚线关系仍待核实，不进入两跳路径。">
        <div className="flex flex-wrap gap-2 mb-4">
          {modes.map(([key, label, count]) => (
            <button key={key} aria-pressed={mode === key}
              className="rounded-full border border-line px-3 py-2 aria-pressed:bg-pine aria-pressed:text-white"
              onClick={() => { setMode(key); select(0) }}>
              {label} · {count}
            </button>
          ))}
        </div>
        <div className="min-w-0 rounded-xl border border-line bg-[#f5f9f7] p-3 sm:p-5">
          <div className="mx-auto max-w-sm rounded-lg bg-pine px-4 py-3 text-center text-white [overflow-wrap:anywhere]">
            <div className="mb-1 text-xs text-[#c3e1d9]">{kinds[center.kind]} · 当前节点</div>
            <strong className="text-base">{center.label}</strong>
          </div>
          {current ? (
            <>
              <div className="ml-[6%] mr-[50%] h-5 rounded-bl-lg border-b border-r border-teal" />
              <div className="ml-[6%] border-l border-teal py-1">
                {rows.slice(start, start + 6).map((row, i) => (
                  <div className="flex min-w-0 items-center py-1" key={row.map(e => e.id).join(':')}>
                    <div aria-hidden className={'w-4 shrink-0 border-t border-teal ' +
                      (row[0].state === 'candidate' ? 'border-dashed' : '')} />
                    <button aria-pressed={start + i === index}
                      className="grid min-w-0 flex-1 gap-1 rounded-lg border border-line bg-white px-3 py-2 text-left aria-pressed:border-teal aria-pressed:ring-1 aria-pressed:ring-teal hover:border-teal"
                      onClick={() => select(start + i)}>
                      {row.map((edge, step) => {
                        const from = step ? other(row[0], center.id) : center.id
                        const to = vertices.get(other(edge, from))!
                        return (
                          <span key={edge.id} className="flex flex-wrap items-center gap-x-2 gap-y-1 [overflow-wrap:anywhere]">
                            <span className="text-muted">{edge.from === from ? '→' : '←'} {edge.label}</span>
                            <strong>{to.label}</strong>
                            <Badge>{kinds[to.kind]}</Badge>
                            {edge.state === 'candidate' && <Badge tone="amber">待核</Badge>}
                          </span>
                        )
                      })}
                    </button>
                  </div>
                ))}
              </div>
            </>
          ) : <p className="mt-4 text-center text-muted">当前范围内未返回此类关系。</p>}
        </div>
        {rows.length > 6 && (
          <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
            <Button disabled={!start} onClick={() => select(start - 6)}>上一组</Button>
            <span>{start + 1}–{Math.min(start + 6, rows.length)} / {rows.length}</span>
            <Button disabled={start + 6 >= rows.length} onClick={() => select(start + 6)}>下一组</Button>
          </div>
        )}
      </Section>
      {current && (
        <Section title="关系依据" sub="同名、同额和重复引用不能单独证明身份、交易或来源独立。">
          <div className="grid min-w-0 gap-5">
            {current.map((edge, i) => {
              const a = vertices.get(edge.from)!
              const b = vertices.get(edge.to)!
              const next = other(edge, i ? other(current[0], center.id) : center.id)
              const candidate = edge.state === 'candidate'
              return (
                <article className="grid min-w-0 gap-3" key={edge.id}>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <Badge tone={candidate ? 'amber' : 'green'}>
                      {candidate ? '待核推断' : a.kind === 'fact' || b.kind === 'fact' ? '事实关联' : '原文记载'}
                    </Badge>
                    <button className="py-1 font-medium text-teal hover:underline"
                      onClick={() => focus(next)}>以此节点继续查找 →</button>
                  </div>
                  <h3 className="font-semibold [overflow-wrap:anywhere]">
                    {a.label} <span className="text-muted">— {edge.label} →</span> {b.label}
                  </h3>
                  <EvidenceSources workspace={workspace} sources={graph.sources.filter(s => edge.sources.includes(s.id))} />
                </article>
              )
            })}
          </div>
        </Section>
      )}
    </div>
  )
}

export function EvidenceGraph(workspace: EvidenceProps) {
  const { ctx, base, lost } = workspace
  const [graph, setGraph] = useState<Graph>()
  const [focus, setFocus] = useState('')
  const [query, setQuery] = useState('')
  const [kind, setKind] = useState('')
  const [error, setError] = useState('')
  const owner = useRef<AbortController | null>(null)
  async function load(center = '', keepFilter = false) {
    owner.current?.abort()
    owner.current = new AbortController()
    const signal = AbortSignal.any([owner.current.signal, ctx.signal])
    const body = center && graph ? { focus: center, version: graph.version } : {}
    setGraph(undefined)
    setError('')
    try {
      const next = await api<Graph>(base + '/organization/evidence-graph', {
        signal, token: ctx.user.csrf_token, body,
      })
      if (signal.aborted) return
      setFocus(center)
      if (!keepFilter) {
        setQuery('')
        setKind('')
      }
      setGraph(next)
    } catch (e) {
      if (signal.aborted) return
      if (e instanceof Failure && [401, 403, 404, 412].includes(e.status)) return lost()
      setError(e instanceof Failure ? e.message : '无法读取本案图谱。')
    }
  }
  useEffect(() => {
    void load()
    return () => owner.current?.abort()
  }, [base, ctx.signal])
  if (error) return <Notice tone="red">{error} <Button onClick={() => void load()}>重新查询</Button></Notice>
  if (!graph) return <p role="status">正在核对权限和证据版本…</p>
  const matches = graph.nodes.filter(n => (!kind || kind === n.kind) && n.label.includes(query.trim()))
  const center = matches.find(n => n.id === focus) ?? matches[0]

  return (
    <div className="grid min-w-0 gap-4">
      <div className="flex flex-wrap items-center gap-3">
        <span className="mr-auto text-muted" role="status">
          获准且已纳入 {graph.eligible} 段 · {graph.nodes.length} 个节点 · {graph.edges.length} 条关系
        </span>
        <Button onClick={() => void load()}>刷新图谱</Button>
      </div>
      {graph.warning && <Notice>{graph.warning}</Notice>}
      {graph.omitted > 0 && <Notice>有 {graph.omitted} 段未覆盖，请结合原件核查。</Notice>}
      {!graph.nodes.length ? (
        <Empty>暂无可展示的关联。请核对本案原件权限和已纳入片段。</Empty>
      ) : (
        <>
          <div className="grid min-w-0 items-center gap-2 sm:grid-cols-[9rem_1fr_1fr]">
            <select aria-label="节点类型" className="field min-w-0" value={kind}
              onChange={e => setKind(e.target.value)}>
              <option value="">全部类型</option>
              {Object.entries(kinds).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
            </select>
            <input aria-label="筛选图谱节点" className="field min-w-0" value={query}
              placeholder="查找姓名、金额或材料" autoComplete="off" onChange={e => setQuery(e.target.value)} />
            <select aria-label="选择图谱节点" className="field min-w-0 truncate"
              value={center?.id ?? ''} disabled={!center} onChange={e => void load(e.target.value, true)}>
              {!center && <option value="">无匹配节点</option>}
              {matches.map(n => <option key={n.id} value={n.id}>{kinds[n.kind]} · {n.label}</option>)}
            </select>
          </div>
          {center && center.id !== focus && graph.engine === 'neo4j' && (
            <div>
              <Button onClick={() => void load(center.id, true)}>仅查询当前节点的路径</Button>
            </div>
          )}
          {center ? (
            <Branches key={center.id} graph={graph} center={center} focus={load} workspace={workspace} />
          ) : <Empty>没有符合条件的节点，请调整类型或关键词。</Empty>}
        </>
      )}
    </div>
  )
}
