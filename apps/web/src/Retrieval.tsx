import { useState, useEffect, useRef } from 'react'
import { api, Failure } from './api'
import { type Props, write } from './intake-api'
import { type Area, link, card } from './organize'
import { type Position } from './parsing'
import { Button, Notice } from './ui'

type Hit = Area & {
  id: string
  item_id: string
  location?: Position
  quote: string
  name: string
  revision: number
  source: string
  entry: boolean
  severity?: string
  rank: number
  fusion: number
  reverse: boolean
  ranks: Record<string, number>
}
type Status = {
  version: string
  eligible: number
  ready: number
  counts: Record<string, number>
  can_build: boolean
}
type Result = {
  version: string
  pack?: string
  rows: Hit[]
  eligible: number
  unindexed: number
  paths: Record<string, string>
  rerank: string
  elapsed_ms: number
}
const fields = {
  person: '主体原文',
  event: '事件原文',
  min: '最低金额（元）',
  max: '最高金额（元）',
  from: '起始日期',
  to: '截止日期',
}
const paths: Record<string, string> = { keyword: '关键词', semantic: '语义', structured: '结构化' }

export function Retrieval({
  ctx,
  root,
  review,
  go,
  verify,
  lost,
}: {
  ctx: Props['ctx']
  root: string
  review: boolean
  go: (id: string, pos: Hit) => void
  verify: (id: string, unit: string) => void
  lost: () => void
}) {
  const base = root + '/retrieval/'
  const [active, setActive] = useState(!review)
  const [status, setStatus] = useState<Status>()
  const [result, setResult] = useState<Result>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState('')
  const seq = useRef(0)
  const signal = ctx.signal
  function fail(e: unknown) {
    if (signal.aborted) return
    setResult(undefined)
    if (e instanceof Failure && [401, 403, 404, 412].includes(e.status)) return lost()
    setError(e instanceof Failure ? e.message : '检索暂不可用，请稍后重试。')
  }
  async function refresh() {
    const s = seq.current
    try {
      const next = await api<Status>(base + 'status' + (review ? '?layer=review' : ''), { signal })
      if (!signal.aborted && s === seq.current) {
        setStatus(next)
        setResult((prev) => (prev?.version === next.version ? prev : undefined))
      }
    } catch (e) {
      if (s === seq.current) fail(e)
    }
  }
  useEffect(() => {
    if (!active) return
    void refresh()
    const t = setInterval(() => void refresh(), 5000)
    return () => {
      clearInterval(t)
      seq.current++
    }
  }, [active, signal, base])
  async function request(mode: string, body: object = {}, hit?: Hit) {
    if (busy) return
    const s = ++seq.current
    setBusy(mode)
    setError('')
    if (!hit) setResult(undefined)
    try {
      if (hit) {
        const next = await api<Hit>(base + (review ? 'review-source/' : 'source/') + hit.id, {
          signal,
        })
        if (signal.aborted || seq.current !== s) return
        if (mode === '核验') verify(next.item_id, next.id)
        else go(next.item_id, next)
      } else if (mode === '构建') {
        await write(ctx, base + 'build', {})
        if (seq.current === s) await refresh()
      } else {
        const next = await api<Result>(base + (review ? 'review' : 'search'), {
          body,
          signal,
          token: ctx.user.csrf_token,
        })
        if (!signal.aborted && seq.current === s) setResult(next)
      }
    } catch (e) {
      if (s === seq.current) fail(e)
    } finally {
      if (s === seq.current) setBusy('')
    }
  }
  const panel = active && (
    <div className="grid min-w-0 gap-3 text-sm">
      <p className="text-muted">
        {review
          ? '仅供初筛。律师核验纳入后才可进入本案检索。'
          : '在本人可读、已核验纳入的原文中查找，含未编目的片段。'}
      </p>
      <form
        className="grid gap-3"
        onChange={() => setResult(undefined)}
        onSubmit={(e) => {
          e.preventDefault()
          const form = new FormData(e.currentTarget)
          const filters = Object.fromEntries(
            Object.keys(fields)
              .filter((k) => form.get(k))
              .map((k) => [k, form.get(k)]),
          )
          void request('检索', { q: form.get('q'), filters })
        }}
      >
        <fieldset className="min-w-0 flex flex-wrap gap-2" disabled={!!busy}>
          <input
            className="field flex-1 min-w-40"
            name="q"
            aria-label={review ? '检索待核线索' : '检索已纳入原文'}
            placeholder="例如，借款是否已实际交付"
            autoComplete="off"
            required
            maxLength={256}
          />
          <Button tone="primary" type="submit" disabled={!!busy}>
            {busy === '检索' ? '检索中…' : '开始检索'}
          </Button>
        </fieldset>
        <details>
          <summary className={link}>限定范围 · 主体、事件、金额和日期</summary>
          <fieldset className="grid sm:grid-cols-3 gap-2 mt-3" disabled={!!busy}>
            {Object.entries(fields).map(([k, label]) => (
              <label key={k}>
                {label}
                <input
                  name={k}
                  className="field w-full"
                  autoComplete="off"
                  type={
                    ['from', 'to'].includes(k)
                      ? 'date'
                      : ['min', 'max'].includes(k)
                        ? 'number'
                        : 'text'
                  }
                  step="any"
                  maxLength={64}
                />
              </label>
            ))}
          </fieldset>
          <p className="text-muted mt-2">
            仅匹配原文明确记载的日期和带单位金额。主体和事件按原文包含的文字筛选。
          </p>
        </details>
      </form>
      {status && (
        <div className="flex flex-wrap items-center gap-3 text-muted" role="status">
          <span>
            本层向量就绪 {status.ready} / {status.eligible} 段
          </span>
          {Object.entries(status.counts).map(([k, n]) => (
            <span key={k}>
              {k} {n} 件
            </span>
          ))}
          {status.can_build && (
            <Button disabled={!!busy} onClick={() => void request('构建')}>
              构建本案索引
            </Button>
          )}
        </div>
      )}
      {error && <Notice>{error}</Notice>}
      {result && (
        <>
          <div className="flex flex-wrap gap-3" role="status">
            {Object.entries(result.paths).map(([k, v]) => (
              <span key={k}>
                {paths[k]} · {v}
              </span>
            ))}
            <span>
              {result.rerank} · {result.elapsed_ms} 毫秒
            </span>
            <span>{result.rows.length} 段命中</span>
          </div>
          {!!result.unindexed && (
            <Notice>还有 {result.unindexed} 段未建立索引。构建完成后请重新检索。</Notice>
          )}
          {!result.rows.length && <p>在已执行的范围内未命中。</p>}
          {result.rows.map((hit) => (
            <article key={hit.id} className={card + ' grid gap-2 break-words'}>
              <header className="flex flex-wrap gap-3 items-center">
                <b>
                  {hit.rank} · {hit.name}
                </b>
                <span>版本 {hit.revision}</span>
                <span>
                  {hit.source === 'AUTO'
                    ? '自动解析'
                    : hit.source === 'MANUAL'
                      ? '人工核对'
                      : '人工摘录'}
                </span>
                <span>{review ? '待核线索' : hit.entry ? '已编目' : '未编入正式条目'}</span>
                {review && hit.severity && (
                  <span>识别检查 · {hit.severity === 'SERIOUS' ? '重点核对' : '常规核对'}</span>
                )}
                {hit.reverse && <strong className="text-rust">可能的反向线索，请核对语境</strong>}
              </header>
              <blockquote className="whitespace-pre-wrap text-base">{hit.quote}</blockquote>
              <footer className="flex flex-wrap items-center gap-3">
                <Button disabled={!!busy} onClick={() => void request('原件', {}, hit)}>
                  定位原件
                </Button>
                {review && (
                  <Button disabled={!!busy} onClick={() => void request('核验', {}, hit)}>
                    进入复核
                  </Button>
                )}
                <details>
                  <summary className={link}>查看排名</summary>
                  融合第 {hit.fusion} 名{' '}
                  {Object.entries(hit.ranks)
                    .map(([k, v]) => paths[k] + '第 ' + v + ' 名')
                    .join(' · ')}
                </details>
              </footer>
            </article>
          ))}
        </>
      )}
    </div>
  )
  return review ? (
    <details
      className={card}
      onToggle={(e) => {
        const open = e.currentTarget.open
        if (!open) {
          seq.current++
          setStatus(undefined)
          setResult(undefined)
          setBusy('')
          setError('')
        }
        setActive(open)
      }}
    >
      <summary className={link}>待核线索</summary>
      {panel}
    </details>
  ) : (
    <section className={card}>{panel}</section>
  )
}
