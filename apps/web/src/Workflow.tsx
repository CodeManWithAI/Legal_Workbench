import { createPortal } from 'react-dom'
import type { ReviewControls } from './ReviewDesk'
import { useEffect, useRef, useState } from 'react'
import { type Data, type Doc, type Group, link } from './organize'
import { type Result, type Segment, positionLabel } from './parsing'
import { type Context } from './case-api'
import { write } from './intake-api'
import { api, Failure } from './api'
import { active, type Options, runStates } from './parsing'
import { SemanticResults, SemanticCost, ModelNotes } from './SemanticResults'
import { Button, Notice } from './ui'

export type ArrangementSeed = { item: string; groups: Group[]; draft?: string }
export type Organize = (seed: ArrangementSeed) => void
type GuideProps = {
  ctx: Context
  base: string
  data: Data
  id: string
  view: string
  choose: (id: string) => void
  open: (page: string, id: string, preview?: boolean, unit?: string) => void
  intake: (doc?: Doc) => void
  arrange: Organize
  lost: () => void
}

type Progress = {
  item: string
  state: string
  preview: boolean
  selected: number
  review: number
  accepted: number
  firstAccepted?: string
  gaps: number
  related: Record<string, Segment>
}

export function needsReview(p: Piece) {
  return !p.eligible && !p.included && p.status !== 'REJECT'
}
export function openIssue(s: Segment) {
  return !['ACCEPT', 'REJECT', 'RESOLVED'].includes(s.review?.status || '') && s.severity !== 'INFO'
}
function missing(run: Result) {
  return (
    run.failed_parts.length +
    run.issues.filter((s) => openIssue(s) && s.severity === 'BLOCK').length
  )
}

export function Guide({
  ctx,
  base,
  data,
  id,
  view,
  choose,
  open,
  intake,
  arrange,
  lost,
}: GuideProps) {
  const [progress, setProgress] = useState<Progress>()
  const [unavailable, warn] = useState(false)
  const doc = data.items.find((x) => x.id === id) || data.items[0]
  const target = doc?.id || ''
  const ready = doc?.source_check === 'CHECKED'
  const canRead = doc?.actions.some((a) =>
    [
      'edit_split',
      'verify_material',
      'confirm_split',
      'verify_fact',
      'confirm_origin',
      'resolve_conflict',
    ].includes(a),
  )
  const inReview = view === '解析与复核'
  const records = data.records.filter((x) => x.items.includes(target) && x.current && !x.impact)
  const draft = records.find((x) => x.topic === '拆分' && x.state !== '已确认')
  const approved = records.find((x) => x.kind === 'material')?.units || []
  const entries = records.filter((x) => x.kind === 'entry' && x.state === '已确认')
  const used = new Set(entries.flatMap((e) => e.deps))
  const unused = approved.filter((u) => !used.has(u))
  const canEdit = doc?.actions.includes('edit_split')
  const canDraft = draft
    ? canEdit || doc.actions.includes('confirm_split')
    : canEdit && unused.length > 0

  // 只读最新授权视图。取消旧请求，避免把 A 件迟到的数量和原文带到 B 件。
  useEffect(() => {
    setProgress(undefined)
    warn(false)
    if (inReview || !ready || !canRead) return
    const controller = new AbortController()
    const signal = AbortSignal.any([controller.signal, ctx.signal])
    let timer: number | undefined
    async function read() {
      try {
        const opts = await api<Options>(base + '/parsing/options', { signal })
        const file = opts.items.find((f) => f.item_id === target)
        if (signal.aborted) return
        if (!file || file.file_version_id !== doc.file_version_id) {
          lost()
          return
        }
        const r = file.runs[0]
        const run =
          r && !file.can_start
            ? await api<Result>(base + '/parsing/runs/' + r.id, { signal })
            : undefined
        if (signal.aborted) return
        if (run && (run.item_id !== target || run.file_version_id !== doc.file_version_id)) {
          lost()
          return
        }
        const parts = run?.passages?.flatMap((g) => g.parts) || []
        const segments = new Map(run?.units.map((u) => [u.id, u]))
        const related: Record<string, Segment> = {}
        for (const part of parts) {
          const source = segments.get(part.id)
          if (part.accepted_id && source) related[part.accepted_id] = source
        }
        setProgress({
          item: target,
          state: run?.status || '',
          preview: opts.enabled && file.can_start,
          selected: parts.filter((p) => p.eligible && !p.included).length,
          firstAccepted: parts.find((p) => p.eligible && !p.included && p.accepted_id)?.id,
          accepted: parts.filter((p) => p.eligible && !p.included && p.accepted_id).length,
          review: parts.filter(needsReview).length + (run?.issues.filter(openIssue).length || 0),
          gaps: run ? missing(run) : 0,
          related,
        })
        if (run && active(run)) timer = window.setTimeout(read, 3000)
      } catch (e) {
        if (signal.aborted) return
        setProgress(undefined)
        if (e instanceof Failure && [401, 403, 404, 412].includes(e.status)) lost()
        else warn(true)
      }
    }
    void read()
    return () => {
      controller.abort()
      clearTimeout(timer)
    }
  }, [target, ready, canRead, ctx.signal, base, inReview, data.version])
  const now = progress?.item === target ? progress : undefined
  const title = !doc
    ? '暂无可见原件'
    : !ready
      ? '来源还需核对'
      : draft
        ? '在办草稿 · ' + draft.state
        : now?.accepted
          ? '已采纳，待纳入 ' + now.accepted + ' 处'
          : unused.length
            ? '已纳入，待整理 ' + unused.length + ' 处'
            : now?.state
              ? runStates[now.state] || '查看进度'
              : !canRead
                ? '原件可查看'
                : unavailable
                  ? '暂时无法获取解析进度'
                  : now
                    ? '尚未解析'
                    : '正在读取进度…'
  const next = !doc
    ? '去收件'
    : !ready
      ? '查看收件与来源'
      : canDraft
        ? draft
          ? '继续在办草稿'
          : '整理已纳入内容'
        : now?.accepted
          ? '核对纳入范围'
          : now?.selected || now?.review
            ? '整理已有结果'
            : now?.gaps
              ? '查看未完成范围'
              : entries.length
                ? '查看本件条目'
                : !canRead
                  ? '查看本件原件'
                  : now?.preview
                    ? '预览本件解析'
                    : now?.state === 'SUCCEEDED'
                      ? '查看整理结果'
                      : '查看解析进度'
  function start() {
    if (!ready) return intake(doc)
    if (canDraft) {
      const selected = unused.map((id) => now?.related[id] || { id, location: {} })
      const groups =
        draft?.groups ||
        seeds(doc, selected, Object.fromEntries(selected.map((seg, i) => [seg.id, unused[i]])))
      return arrange({ item: target, draft: draft?.id, groups })
    }
    open(
      next === '查看本件条目' ? '证据条目' : canRead ? '解析与复核' : '原始文件',
      target,
      !!now?.preview,
      now?.firstAccepted,
    )
  }
  return (
    <div className="mb-4 rounded-lg border border-line bg-paper px-4 py-3">
      {!inReview && (
        <div className="flex items-center gap-3 flex-wrap mt-3">
          {doc && (
            <select
              aria-label="办理材料"
              value={target}
              onChange={(e) => choose(e.target.value)}
              className="field max-w-72"
            >
              {data.items.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.original_name}
                </option>
              ))}
            </select>
          )}
          <span role="status" data-testid="workflow-progress" className="text-sm text-muted flex-1">
            {title}
            {now?.state &&
              ' · 可集中处理 ' +
                now.selected +
                ' 处 · 需核对 ' +
                now.review +
                ' 项 · 缺口 ' +
                now.gaps +
                ' 处'}
            {!!entries.length && ' · 已生成 ' + entries.length + ' 条'}
          </span>
          <Button tone="primary" onClick={start}>
            {next}
          </Button>
        </div>
      )}
    </div>
  )
}

export type Piece = {
  id: string
  start: number
  end: number
  eligible: boolean
  status: string
  accepted_id?: string
  blocked?: boolean
  review_decision?: string
  included?: boolean
}
export type Passage = {
  parts: Piece[]
  risks: string[]
  text: string
  boundary: 'hard' | 'soft' | 'join'
}
type ReadProps = {
  controls: ReviewControls
  groups: Passage[]
  changes: Boundaries
  adjust: (changes: Boundaries) => void
  ctx: Context
  base: string
  doc: Doc
  run: Result
  go: (unit: Segment) => void
  canDecide: boolean
  lost: () => void
  arrange: Organize
  filter: string
  shown: Set<string>
  onlyIssues: boolean
  showIssues: () => void
}

const tags: Record<string, string> = {
  AMOUNT: '金额',
  ACCOUNT: '账户',
  PERSON: '主体',
  ORG: '机构',
  DATE: '日期',
  RELATIVE_DATE: '相对时间',
  EVENT: '行为',
  NEGATION: '否定表述',
  DOCUMENT: '材料类型',
  SPLIT: '建议起点',
}
function seeds(doc: Doc, units: Segment[], ids: Record<string, string>) {
  const labels = new Set<string>()
  const groups: Group[] = []
  for (const u of units) {
    if (!ids[u.id]) continue
    const start =
      approved(u) === u.text ? u.candidates?.find((x) => x.kind === 'SPLIT')?.value : undefined
    if (start || !groups.length) {
      labels.clear()
      const document =
        approved(u) === u.text ? u.candidates?.find((c) => c.kind === 'DOCUMENT')?.value : undefined
      const kind =
        typeof document === 'string'
          ? document
          : u.kind === 'TRANSCRIPT'
            ? '视听资料'
            : u.kind === 'TRANSACTION'
              ? '交易记录'
              : u.kind === 'MESSAGE'
                ? '聊天记录'
                : doc.category || '待核分类'
      groups.push({
        title: (typeof start === 'string' ? start : doc.original_name).slice(0, 160),
        category: kind,
        tags: '',
        units: [],
      })
    }
    const group = groups[groups.length - 1]
    group.units.push(ids[u.id])
    if (approved(u) === u.text)
      for (const c of u.candidates || [])
        if (tags[c.kind] && !['SPLIT', 'DOCUMENT'].includes(c.kind)) labels.add(tags[c.kind])
    group.tags = [...labels].join('，')
  }
  return groups
}

type Boundaries = Record<string, boolean>
function approved(u?: Segment) {
  return (
    u?.review?.history
      .slice()
      .reverse()
      .find((h) => h.action === 'ACCEPT')?.text ||
    u?.text ||
    ''
  )
}

export function readingGroups(run: Result, changes: Boundaries) {
  const index = new Map(run.units.map((u) => [u.id, u]))
  const groups: Passage[] = []
  for (const group of run.passages || []) {
    group.parts.forEach((p, i) => {
      const join = (group.boundary !== 'hard' || i > 0) && (changes[p.id] ?? i > 0)
      if (!join || !groups.length)
        groups.push({ parts: [], text: '', risks: [], boundary: i ? 'join' : group.boundary })
      const cur = groups[groups.length - 1]
      cur.parts.push(p)
      cur.text += approved(index.get(p.id))
      cur.risks = [...new Set([...cur.risks, ...group.risks])]
    })
  }
  return groups
}

export function Reading({
  controls,
  ctx,
  base,
  doc,
  run,
  go,
  canDecide,
  lost,
  arrange,
  filter,
  shown,
  onlyIssues,
  showIssues,
  groups,
  changes,
  adjust,
}: ReadProps) {
  const [selected, select] = useState<string[]>([])
  const [reason, why] = useState('')
  const [busy, wait] = useState(false)
  const [msg, tell] = useState('')
  const modal = useRef<HTMLDialogElement>(null)
  const [unknown, setUnknown] = useState(false)
  const writing = useRef(false)
  const intent = useRef({ signature: '', key: '' })
  const live = useRef(true)
  useEffect(() => {
    live.current = true
    return () => {
      live.current = false
    }
  }, [])
  const index = new Map(run.units.map((u) => [u.id, u]))
  const pieces = groups.flatMap((g) => g.parts)
  // 展示连读上下文，但批量范围严格跟随下方筛选出的原单元。
  const visible = groups.filter((g) => g.parts.some((p) => shown.has(p.id)))
  const selectable = (p: Piece) => shown.has(p.id) && p.eligible && !p.included
  const eligible = pieces.filter(selectable).map((p) => p.id)
  const selectedSet = new Set(selected)
  const chosen = eligible.filter((k) => selectedSet.has(k))
  const chosenSet = new Set(chosen)
  const count = pieces.filter(needsReview).length
  const issues = run.issues.filter(openIssue)
  const available = pieces.filter((p) => p.eligible && !p.included)
  const preview = seeds(doc, run.units, Object.fromEntries(chosen.map((id) => [id, id])))
  function toggle(ids: string[]) {
    select(
      ids.every((id) => chosenSet.has(id))
        ? chosen.filter((k) => !ids.includes(k))
        : [...new Set([...chosen, ...ids])],
    )
  }
  function close() {
    if (writing.current) return
    controls.freeze(false)
    modal.current?.close()
    setUnknown(false)
    tell('')
  }
  async function include(advance = false) {
    if (writing.current || !reason.trim() || !chosen.length) return
    writing.current = true
    controls.freeze(true)
    const body = {
      file_version_id: run.file_version_id,
      run_id: run.id,
      source_revision: run.source_revision,
      reason,
      selected: chosen.map((id) => ({ id, revision: index.get(id)!.review!.revision })),
    }
    const signature = JSON.stringify([run.item_revision, body])
    if (intent.current.signature !== signature)
      intent.current = { signature, key: crypto.randomUUID() }
    wait(true)
    tell('')
    try {
      if (unknown) {
        // 先检查当前版本，已生效时用原幂等键取回同一次决定的完整回执。
        const latest = await api<Result>(base + '/parsing/runs/' + run.id, { signal: ctx.signal })
        if (ctx.signal.aborted || !live.current) return
        if (latest.file_version_id !== run.file_version_id || latest.item_id !== doc.id)
          return lost()
        const included = new Set(
          latest.passages.flatMap((g) => g.parts.filter((p) => p.included).map((p) => p.id)),
        )
        if (!chosen.every((id) => included.has(id))) {
          setUnknown(false)
          tell('尚未查到全部所选内容的纳入记录。可沿用本次请求重试，或取消后刷新状态。')
          return
        }
      }
      const res = await write<{ id: string; versions: Record<string, string> }>(
        ctx,
        base + '/organization/items/' + doc.id + '/batch-reviews',
        body,
        run.item_revision,
        intent.current.key,
      )
      if (ctx.signal.aborted || !live.current) return
      if (!res.id || !chosen.every((id) => res.versions?.[id]))
        throw new Failure(503, '回执不完整。')
      setUnknown(false)
      if (advance) {
        modal.current?.close()
        select([])
        why('')
        controls.after(
          res.id,
          !!(count || issues.length || missing(run) || available.length > chosen.length),
        )
      } else arrange({ item: doc.id, groups: seeds(doc, run.units, res.versions) })
    } catch (e) {
      if (ctx.signal.aborted || !live.current) return
      if (e instanceof Failure && [401, 403, 404, 412].includes(e.status)) lost()
      else if (!(e instanceof Failure) || e.status >= 500) {
        setUnknown(true)
        tell('结果尚不明确，请先查询回执。')
      } else tell(e.message)
    } finally {
      writing.current = false
      if (live.current) {
        wait(false)
        if (!modal.current?.open) controls.freeze(false)
      }
    }
  }
  if (!groups.length) return null
  function locate(id: string) {
    const u = index.get(id)
    if (!u) return
    go(u)
    requestAnimationFrame(() => document.getElementById('review-original')?.focus())
  }
  const proposed = seeds(doc, run.units, Object.fromEntries(pieces.map((p) => [p.id, p.id])))
  const fields = run.units.flatMap((u) =>
    approved(u) !== u.text
      ? []
      : u.candidates
          ?.filter((c) => tags[c.kind] && typeof c.value === 'string')
          .map((c) => ({ unit: u.id, label: tags[c.kind], value: String(c.value) })) || [],
  )
  return (
    <section aria-label="整理结果" className="rounded-lg border border-line overflow-hidden">
      {controls.actions &&
        canDecide &&
        createPortal(
          <>
            <Button
              tone="primary"
              disabled={!chosen.length || busy}
              onClick={() => {
                controls.freeze(true)
                modal.current?.showModal()
              }}
            >
              核验并下一件
            </Button>
            <dialog
              ref={modal}
              aria-label="核对本件范围"
              onCancel={(e) => {
                e.preventDefault()
                if (!unknown) close()
              }}
              className="m-auto w-[min(32rem,94vw)] max-h-[88dvh] overflow-auto rounded-xl p-5 text-ink shadow-lg backdrop:bg-pine/45"
            >
              <div className="grid gap-3">
                <h3 className="font-bold text-lg break-all">核对本件范围 · {doc.original_name}</h3>
                <p>
                  本次仅纳入所选 {chosen.length} 处，保留待核 {count} 段、疑点 {issues.length}{' '}
                  项，未覆盖或暂停使用 {missing(run)} 处。
                </p>
                <ol className="max-h-48 overflow-auto divide-y divide-line rounded-lg bg-paper p-3">
                  {chosen.map((id) => (
                    <li key={id} className="py-2 break-words">
                      <strong>{positionLabel(index.get(id)?.location)}</strong>　
                      {approved(index.get(id))}
                    </li>
                  ))}
                </ol>
                {issues.length > 0 && (
                  <details>
                    <summary className={link}>留待核实的疑点</summary>
                    {issues.map((s) => (
                      <p key={s.id}>
                        {positionLabel(s.location)} · {s.detail || s.text || '待核'}
                      </p>
                    ))}
                  </details>
                )}
                <label>
                  共同核验依据
                  <input
                    className="field"
                    value={reason}
                    disabled={busy || unknown}
                    maxLength={500}
                    onChange={(e) => why(e.target.value)}
                  />
                </label>
                <small className="text-muted">收到回执后继续阅读。证据条目和事实需单独确认。</small>
                {msg && <Notice>{msg}</Notice>}
                <div className="flex gap-2 justify-end">
                  <Button disabled={busy || unknown} onClick={close}>
                    取消
                  </Button>
                  <Button
                    disabled={busy || !reason.trim()}
                    tone="primary"
                    onClick={() => void include(true)}
                  >
                    {busy ? '处理中…' : unknown ? '查询回执' : '确认核验并继续'}
                  </Button>
                </div>
              </div>
            </dialog>
          </>,
          controls.actions,
        )}
      <div className="bg-paper p-4 grid gap-2">
        <div className="flex gap-4 items-baseline flex-wrap">
          <h3 className="font-bold">整理结果</h3>
          <span className="text-muted text-sm">
            {pieces.length} 个片段 → {groups.length} 个段落 · 建议 {proposed.length} 组
          </span>
          <button className={link + ' ml-auto'} onClick={showIssues}>
            查看疑点（{count} 段 · {issues.length} 项）
          </button>
        </div>
        <p className="text-xs text-muted">
          本地规则建议 · {proposed[0]?.category || doc.category || '类型待核'}
        </p>
        <div className="flex flex-wrap gap-1">
          {fields
            .filter((f) => ['主体', '机构', '日期', '相对时间', '金额'].includes(f.label))
            .slice(0, 6)
            .map((f, i) => (
              <button
                key={i}
                className="text-xs text-teal border border-line bg-white rounded-md px-2 py-1 text-left"
                onClick={() => locate(f.unit)}
              >
                {f.label} · {f.value} ↗
              </button>
            ))}
        </div>
        <p className="text-sm break-words">
          <span className="font-semibold">原文摘录　</span>
          {groups[0].text.slice(0, 110)}
          {groups[0].text.length > 110 ? '…' : ''}
        </p>
        <p className="text-sm text-muted">
          本地规则 · 可集中处理 {available.length} 处，已采纳待纳入{' '}
          {available.filter((p) => p.accepted_id).length} 处，已纳入{' '}
          {pieces.filter((p) => p.included).length} 处。
          {missing(run) > 0 && '另有 ' + missing(run) + ' 处未覆盖或暂停使用。'}
        </p>
        <SemanticCost usage={run.semantic_usage} />
        {run.semantic_notes?.length || (run.semantic_usage && run.semantic_usage.enabled) ? (
          <ModelNotes
            key={run.id + ':' + run.revision}
            notes={run.semantic_notes ?? []}
            approved={approved}
            groups={visible}
            index={index}
            go={locate}
          />
        ) : (
          <p className="text-sm text-muted">当前没有可核对的 Flash 建议，可继续本地复核。</p>
        )}
      </div>
      <details className="p-4 border-t border-line">
        <summary className={link}>查看整理明细 · 对照原文和调整段落</summary>
        <div className="grid gap-2 py-3 text-sm">
          <p>
            <strong>建议分组　</strong>
            {proposed.map((g) => g.title + '（' + g.units.length + ' 处）').join('、')}
            。按可识别的材料标题和原始顺序建议，律师可在草稿调整。
          </p>
          <SemanticResults groups={visible} index={index} go={locate} />
          {fields.length > 0 && (
            <details>
              <summary className={link}>查看本地提取线索和出处（{fields.length} 项）</summary>
              <div className="grid gap-2 max-h-56 overflow-auto py-2">
                {fields.map((f, i) => (
                  <button key={i} className={link + ' text-left'} onClick={() => locate(f.unit)}>
                    {f.label} · {f.value}　{positionLabel(index.get(f.unit)?.location)} ↗
                  </button>
                ))}
              </div>
            </details>
          )}
          <small className="text-muted">
            段落按原文位置连读。拆开或连读只改变当前阅读方式，原件、疑点和核验状态不变。
          </small>
        </div>
        <div className="max-h-96 overflow-auto mt-2 divide-y divide-line">
          {visible.map((g) => {
            const first = g.parts.find((p) => shown.has(p.id))!,
              ids = g.parts.filter(selectable).map((p) => p.id)
            return (
              <div className="py-3 grid gap-2 break-words" key={first.id}>
                <div className="flex gap-3 text-sm flex-wrap items-center">
                  {canDecide && ids.length > 0 && (
                    <label>
                      <input
                        type="checkbox"
                        checked={ids.every((i) => chosenSet.has(i))}
                        onChange={() => toggle(ids)}
                      />{' '}
                      {filter.trim() ? '选用本段筛选出的合格内容' : '选用本段合格内容'}
                    </label>
                  )}
                  <button className={link} onClick={() => locate(first.id)}>
                    {positionLabel(index.get(first.id)!.location)} · 对照原件
                  </button>
                  {g.boundary !== 'hard' && !filter && !onlyIssues && (
                    <button
                      className={link}
                      onClick={() => adjust({ ...changes, [first.id]: true })}
                    >
                      与上一段连读
                    </button>
                  )}
                  {g.risks.length > 0 && <span className="text-rust">{g.risks.join('、')}</span>}
                </div>
                <p className="whitespace-pre-wrap">{g.text}</p>
                <details>
                  <summary className="text-sm text-teal cursor-pointer">
                    展开 {g.parts.length} 处原文与核验状态
                  </summary>
                  {g.parts.map((p, i) => {
                    const u = index.get(p.id)!
                    return (
                      <div key={p.id} className="flex items-baseline gap-2 mt-2 text-sm">
                        {canDecide && ids.includes(p.id) && (
                          <input
                            type="checkbox"
                            aria-label={'选用原段 ' + positionLabel(u.location)}
                            checked={chosenSet.has(p.id)}
                            onChange={() => toggle([p.id])}
                          />
                        )}
                        <span className="shrink-0">
                          {p.review_decision
                            ? p.review_decision + ' · 可回「原始文件」核查'
                            : p.included
                              ? '已纳入'
                              : p.blocked
                                ? '暂停使用'
                                : p.accepted_id
                                  ? '已采纳'
                                  : p.status === 'REJECT'
                                    ? '已驳回'
                                    : p.eligible
                                      ? '普通'
                                      : '待核'}
                        </span>
                        <button className={link + ' text-left'} onClick={() => locate(p.id)}>
                          {positionLabel(u.location)} · {u.text} ↗
                        </button>
                        {i > 0 && (
                          <button
                            className="shrink-0 text-teal"
                            onClick={() => adjust({ ...changes, [p.id]: false })}
                          >
                            从此拆开
                          </button>
                        )}
                      </div>
                    )
                  })}
                </details>
              </div>
            )
          })}
        </div>
        <button className={link + ' mt-3'} onClick={() => adjust({})}>
          还原段落
        </button>
      </details>
      {canDecide && (
        <div className="p-4 border-t border-line grid gap-3">
          <div className="flex gap-3 items-center flex-wrap">
            <label>
              <input
                type="checkbox"
                disabled={busy || !eligible.length}
                checked={!!eligible.length && chosen.length === eligible.length}
                onChange={() => toggle(eligible)}
              />{' '}
              选择当前范围可纳入内容
            </label>
            <span className="text-muted text-sm">
              已选 {chosen.length} 处 · 未选 {pieces.length - chosen.length} 处
            </span>
            {chosen.length > 0 && (
              <button className={link} onClick={() => select([])}>
                清空选择
              </button>
            )}
          </div>
          {chosen.length > 0 && (
            <>
              <details>
                <summary className={link}>核对所选原文与分组（{preview.length} 组）</summary>
                {preview.map((g) => (
                  <div key={g.units[0]}>
                    <strong>
                      {g.title} · {g.units.length} 处
                    </strong>
                    <div className="max-h-48 overflow-auto grid gap-2 py-2">
                      {g.units.map((k) => {
                        const u = index.get(k)!
                        return (
                          <button key={k} className={link + ' text-left'} onClick={() => locate(k)}>
                            {positionLabel(u.location)} · {approved(u)} ↗
                          </button>
                        )
                      })}
                    </div>
                  </div>
                ))}
                {chosen.length < pieces.length && (
                  <p>
                    其余 {pieces.length - chosen.length}{' '}
                    处不在本次范围内。已纳入内容保留，未处理疑点和缺口待另行核对。
                  </p>
                )}
              </details>
              <div className="flex gap-2 flex-wrap">
                <input
                  className="field basis-full"
                  aria-label="本次纳入依据"
                  value={reason}
                  onChange={(e) => why(e.target.value)}
                  placeholder="填写本次所选内容的共同核验依据"
                />
                <Button
                  disabled={!reason.trim() || busy}
                  tone="primary"
                  onClick={() => void include()}
                >
                  {unknown ? '查询纳入回执' : '批量核验并纳入'}
                </Button>
              </div>
              <small>仅处理以上所选原文。疑点可留后核实，下一步核对草稿再生成条目。</small>
            </>
          )}
          {msg && <Notice>{msg}</Notice>}
        </div>
      )}
    </section>
  )
}
