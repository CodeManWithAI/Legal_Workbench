import { createPortal } from 'react-dom'
import type { ReviewControls } from './ReviewDesk'
import { useState, useEffect } from 'react'
import { showDate, type Context } from './case-api'
import { type Doc, link } from './organize'
import {
  type FileOption,
  type Position,
  type Result,
  type Save,
  type Segment,
  type Review,
  positionLabel,
  inPage,
  pageArea,
} from './parsing'
import { Badge, Button, Notice } from './ui'
import { ParsedSource } from './ParsedSource'
import { Preview } from './Preview'

import { Reading, type Organize, readingGroups, needsReview, openIssue } from './Workflow'

type Props = {
  controls: ReviewControls
  arrange: Organize
  enabled: boolean
  ctx: Context
  base: string
  doc: Doc
  run: Result
  old?: Result
  file: FileOption
  save: Save
  lost: () => void
  choose: (item: string, run: string, unit: string) => void
  target: string
}

const types: Record<string, string> = {
  TEXT: '正文',
  HEADING: '标题',
  CELL: '单元格',
  MESSAGE: '消息',
  OCR: '图片文字',
  TRANSACTION: '流水',
  AUDIO: '转写',
  VIDEO: '画面',
  SPEECH: '发言',
  FRAME: '关键帧',
  TRANSCRIPT: '语音转写',
  FRAME_TEXT: '画面文字',
}
const levels = ['BLOCK', 'SERIOUS', 'NORMAL', 'INFO']
const levelNames = ['暂停使用', '律师核验', '一般问题', '提示']
const reviewNames: Record<string, string> = {
  OPEN: '待核',
  PENDING: '待核',
  CLAIMED: '已领取',
  SUGGESTED: '已建议',
  ACCEPTED: '已采纳',
  REJECTED: '已驳回',
  RETURNED: '已退回',
  SUPPLEMENT: '待补',
  RESOLVED: '已处理',
  CLAIM: '领取',
  RELEASE: '释放',
  SUGGESTIONS: '修改建议',
  ACCEPT: '已采纳',
  REJECT: '已驳回',
  RETURN: '已退回',
}
const issue = (s: Segment) =>
  s.severity
    ? levelNames[levels.indexOf(s.severity)] || '待核问题'
    : types[s.kind || ''] || '原文片段'
const status = (r: Review) => reviewNames[r.status] || '待核'
const words = (s: Segment) => s.text || s.detail || '内容待补录'
const display = (v: unknown): string => {
  if (Array.isArray(v)) return v.map(display).join('、')
  if (v && typeof v === 'object') return Object.values(v).map(display).join(' · ')
  return String(v ?? '未知')
}
const region = (s: Segment) => {
  const { end: _end, ...location } = s.location || {}
  return JSON.stringify([s.kind, location])
}
function samePosition(a: Position, b: Position) {
  if (!a?.type || a.type !== b?.type) return false
  // 失败时只记录分片，重解析后可能多出说话人。音轨和起止毫秒必须完全一致。
  if (a.type === 'audio') {
    return (
      Number.isInteger(a.track) &&
      a.track === b.track &&
      a.start_ms != null &&
      a.end_ms != null &&
      a.end_ms > a.start_ms &&
      a.start_ms === b.start_ms &&
      a.end_ms === b.end_ms
    )
  }
  const fields = Object.keys(a).sort()
  return (
    fields.length > 1 &&
    fields.length === Object.keys(b).length &&
    JSON.stringify(a, fields) === JSON.stringify(b, fields)
  )
}

export function ParseReviews({
  controls,
  arrange,
  enabled,
  ctx,
  base,
  doc,
  run,
  old,
  file,
  save,
  lost,
  choose,
  target,
}: Props) {
  const [selected, select] = useState(target)
  useEffect(() => {
    select(target)
  }, [target])
  const [filter, setFilter] = useState('')
  const [onlyIssues, setOnlyIssues] = useState(false)
  const [limit, setLimit] = useState(100)
  const issues = [...run.issues].sort(
    (a, b) => levels.indexOf(a.severity!) - levels.indexOf(b.severity!),
  )
  const [changes, adjust] = useState<Record<string, boolean>>({})
  const groups = readingGroups(run, changes)
  const pieces = new Map(run.passages?.flatMap((g) => g.parts.map((p) => [p.id, p] as const)))
  const rows = [
    ...(onlyIssues ? issues.filter(openIssue) : issues),
    ...(onlyIssues
      ? run.units.filter((u) => {
          const p = pieces.get(u.id)
          return p && needsReview(p)
        })
      : run.units),
  ].filter((s) =>
    [words(s), positionLabel(s.location), issue(s)].some((str) => str.includes(filter.trim())),
  )
  const current =
    rows.find((s) => s.id === selected) ||
    (selected === target && target && !filter && !onlyIssues ? undefined : rows[0])
  const index = current ? run.units.findIndex((u) => u.id === current.id) : -1
  const prior =
    old?.item_id === run.item_id && old.file_version_id === run.file_version_id ? old : undefined
  const previous =
    current &&
    prior?.units.find((u) =>
      current.location?.type === 'audio'
        ? u.kind === current.kind && samePosition(u.location, current.location)
        : region(u) === region(current),
    )
  const supplements =
    current && prior
      ? prior.issues
          .filter((s) => samePosition(s.location, current.location))
          .flatMap((s) => s.review?.history || [])
          .filter((h) => h.action === 'ACCEPT' && h.text?.trim())
      : []
  const relations = current && run.relations?.filter((r) => r.unit_ids.includes(current.id))
  const activeGroup = groups.find((g) => g.parts.some((p) => p.id === current?.id))
  const groupSegments =
    activeGroup?.parts.map((p) => run.units.find((u) => u.id === p.id)!).filter(Boolean) || []
  const quote = current?.text
  const r = current?.review
  const historical = file.runs[0]?.id !== run.id
  useEffect(() => {
    if (!current || ctx.signal.aborted) return
    const url = new URL(location.href)
    if (url.searchParams.get('item') !== run.item_id) return
    url.searchParams.set('unit', current.id)
    url.searchParams.set('run', run.id)
    history.replaceState(null, '', url)
  }, [current?.id, run.id, ctx.signal])
  const gotoUnit = (u: Segment) => {
    if (!rows.includes(u)) {
      setOnlyIssues(false)
      setFilter('')
    }
    select(u.id)
    setLimit(Math.max(limit, issues.length + run.units.indexOf(u) + 1))
  }
  if (!run.units.length && !issues.length) return null
  return (
    <div className="grid gap-4 mt-4 border-t border-line pt-4">
      {!historical && (
        <Reading
          key={[run.id, run.item_revision, filter, onlyIssues].join(':')}
          controls={controls}
          changes={changes}
          adjust={adjust}
          groups={groups}
          ctx={ctx}
          base={base}
          doc={doc}
          run={run}
          go={gotoUnit}
          canDecide={
            enabled && file.can_decide && ['SUCCEEDED', 'PARTIAL_SUCCESS'].includes(run.status)
          }
          lost={lost}
          arrange={arrange}
          filter={filter}
          shown={new Set(rows.map((r) => r.id))}
          onlyIssues={onlyIssues}
          showIssues={() => {
            setFilter('')
            setOnlyIssues(true)
            requestAnimationFrame(() => document.getElementById('review-original')?.focus())
          }}
        />
      )}
      <div className="flex gap-3 items-center flex-wrap">
        <h3 id="review-original" tabIndex={-1} className="text-base font-bold">
          原件对照
        </h3>
        <span className="text-muted">
          {run.units.length} 段 · {issues.length} 个提示与问题
        </span>
        {historical && <Badge tone="amber">历史版本</Badge>}
        <label className="flex items-center gap-2 ml-auto">
          <input
            type="checkbox"
            checked={onlyIssues}
            onChange={(e) => setOnlyIssues(e.target.checked)}
          />
          仅看问题
        </label>
        <input
          type="search"
          className="field max-w-60"
          aria-label="筛选解析片段"
          placeholder="查找位置或文字"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        />
      </div>
      <div className="max-h-48 overflow-auto divide-y divide-line rounded-lg border border-line">
        {rows.slice(0, limit).map((s) => (
          <button
            key={s.id}
            className={
              'flex w-full gap-2 flex-wrap items-center text-left px-3 py-2 ' +
              (s.id === current?.id ? 'bg-canvas' : 'hover:bg-paper')
            }
            onClick={() => gotoUnit(s)}
          >
            <Badge tone={s.severity ? 'amber' : 'neutral'}>{issue(s)}</Badge>
            <span className="text-teal break-all">{positionLabel(s.location)}</span>
            <span className="min-w-32 flex-1 truncate">{words(s)}</span>
            {s.review && <span className="text-xs text-muted">{status(s.review)}</span>}
          </button>
        ))}
        {!current && <p className="p-3 text-muted">暂无符合条件的片段。</p>}
        {rows.length > limit && <Button onClick={() => setLimit(limit + 100)}>查看更多片段</Button>}
      </div>
      {current && (
        <div className="grid min-w-0 gap-4 items-start">
          {controls.source &&
            createPortal(
              <div className="min-w-0">
                <div className="flex flex-wrap gap-2 mb-2 text-xs items-center">
                  <Badge tone="amber">{positionLabel(current.location)}</Badge>
                  {inPage(doc.original_name) && (!current.location?.w || !current.location.h) && (
                    <span>仅定位到整页，请人工核对</span>
                  )}
                  {groupSegments.length > 1 &&
                    groupSegments.map((u, n) => (
                      <button key={u.id} className={link} onClick={() => gotoUnit(u)}>
                        引文 {n + 1} · {positionLabel(u.location)}
                      </button>
                    ))}
                </div>
                {inPage(doc.original_name) ? (
                  <PageSource
                    key={current.id}
                    doc={doc}
                    base={base}
                    ctx={ctx}
                    current={current}
                    units={run.units}
                    go={gotoUnit}
                    related={groupSegments
                      .filter((u) => u.id !== current.id)
                      .map((u) => pageArea(u.location))}
                    lost={lost}
                  />
                ) : (
                  <ParsedSource
                    doc={doc}
                    base={base}
                    ctx={ctx}
                    location={current.location}
                    passage={groupSegments.map((u) => u.location)}
                    quote={quote}
                    lost={lost}
                  />
                )}
                <div className="mt-4 border-t border-line pt-3">
                  <p className="text-xs text-muted mb-2">选择原文，查看对应候选与核验记录</p>
                  <div className="grid gap-2 max-h-52 overflow-auto">
                    {rows.slice(0, limit).map((u) => (
                      <button
                        key={u.id}
                        className={
                          'text-left rounded-lg p-2 ' +
                          (current.id === u.id ? 'bg-teal/10 text-teal' : 'hover:bg-paper')
                        }
                        onClick={() => {
                          gotoUnit(u)
                          requestAnimationFrame(() =>
                            document
                              .getElementById('review-detail')
                              ?.focus({ preventScroll: false }),
                          )
                        }}
                      >
                        <span className="block text-xs text-muted">
                          {positionLabel(u.location)}
                        </span>
                        {words(u)}
                      </button>
                    ))}
                  </div>
                </div>
              </div>,
              controls.source,
            )}
          <div id="review-detail" tabIndex={-1} className="grid gap-3 min-w-0 break-words">
            <div className="flex gap-2 items-center flex-wrap">
              <strong>
                {issue(current)} · {positionLabel(current.location)}
              </strong>
              {r && <Badge>{status(r)}</Badge>}
              {current.quality && (
                <small className="text-muted">
                  识别可信度{' '}
                  {current.quality.confidence == null
                    ? '未知'
                    : Math.round(current.quality.confidence * 100) + '%'}
                </small>
              )}
            </div>
            {activeGroup && groupSegments.length > 1 && (
              <div className="border-l-2 border-teal pl-3">
                <strong>连读原文 · {groupSegments.length} 处</strong>
                <p className="mt-1 whitespace-pre-wrap">{activeGroup.text}</p>
                <small className="text-muted">下方单条操作只处理当前选中的原文。</small>
              </div>
            )}
            {activeGroup?.risks.length &&
            !historical &&
            !['ACCEPT', 'REJECT'].includes(r?.status || '') ? (
              <Notice>{activeGroup.risks.join('、')}</Notice>
            ) : null}
            {current.code ? (
              <Notice>{current.detail}</Notice>
            ) : (
              <p
                className="rounded-lg p-3 bg-paper whitespace-pre-wrap max-h-56 overflow-auto"
                data-testid="parsed-text"
              >
                {quote}
              </p>
            )}
            {current.kind === 'MESSAGE' && (
              <p className="text-muted">
                {current.quality?.sender || '发送者待核'} ·{' '}
                {current.quality?.recorded_time || '时间待核'}
              </p>
            )}
            {current.quality?.hidden && <Notice>原表中为隐藏内容。</Notice>}
            {prior && (
              <div className="rounded-lg border border-line p-3">
                <strong>上一版同位置 · {showDate(prior.created_at)}</strong>
                {!previous && !supplements.length && <p>未找到同位置的上一版片段。</p>}
                {previous && (
                  <p className="whitespace-pre-wrap">
                    {previous.text === quote ? '识别文字未变化。' : previous.text}
                  </p>
                )}
                {previous?.review && <History review={previous.review} />}
                {supplements.map((h, i) => (
                  <div key={i} className="mt-2" data-testid="previous-supplement">
                    <Badge>人工补录</Badge> {h.author} · {showDate(h.created_at)}
                    <p className="whitespace-pre-wrap">{h.text}</p>
                  </div>
                ))}
              </div>
            )}
            {index >= 0 && run.units.length > 1 && (
              <div className="grid gap-2 text-sm">
                {[index - 1, index + 1].map(
                  (n) =>
                    run.units[n] && (
                      <button
                        key={n}
                        className={link + ' text-left truncate'}
                        onClick={() => gotoUnit(run.units[n])}
                      >
                        {n < index ? '上一段' : '下一段'} · {words(run.units[n])}
                      </button>
                    ),
                )}
              </div>
            )}
            {!!current.candidates?.length && (
              <div className="grid gap-1">
                <strong>待核候选</strong>
                {current.candidates.map((c, i) => (
                  <p key={i}>
                    {c.label || '候选'} · {display(c.value)}
                  </p>
                ))}
              </div>
            )}
            {relations?.map((rel, i) => (
              <div key={rel.id || i} className="border-l-2 border-teal pl-3">
                <strong>关联建议 · {rel.label}</strong>
                <p>{rel.detail}</p>
                {rel.unit_ids.map((id, j) => {
                  if (id === current.id) return null
                  const item = rel.item_ids?.[j]
                  const version = rel.run_ids?.[j]
                  const u = run.units.find((s) => s.id === id)
                  if (u)
                    return (
                      <button key={id} className={link} onClick={() => gotoUnit(u)}>
                        {positionLabel(u.location)}
                      </button>
                    )
                  return (
                    item &&
                    version && (
                      <button key={id} className={link} onClick={() => choose(item, version, id)}>
                        查看另一份材料的原文
                      </button>
                    )
                  )
                })}
                {rel.id && rel.status && (
                  <RelatedDecision
                    key={rel.id + ':' + rel.revision}
                    entry={rel}
                    save={save}
                    historical={historical}
                  />
                )}
              </div>
            ))}
            {r && (
              <>
                {!historical && (file.can_review || file.can_decide) && (
                  <ReviewEditor key={r.id + ':' + r.revision} review={r} file={file} save={save} />
                )}
                <History review={r} />
              </>
            )}
            <Button
              onClick={() =>
                ctx.open(base + '?tab=证据材料库&item=' + doc.id + '&batch=' + doc.submission_id)
              }
            >
              回到原始文件与纳入决定
            </Button>
          </div>
        </div>
      )}
    </div>
  )
}
function PageSource({
  units,
  go,
  related,
  doc,
  current,
  base,
  ctx,
  lost,
}: Pick<Props, 'doc' | 'base' | 'ctx' | 'lost'> & {
  units: Segment[]
  go: (u: Segment) => void
  current: Segment
  related?: import('./organize').Area[]
}) {
  const [area, change] = useState(() => pageArea(current.location || {}))
  if (!current.location?.page && doc.original_name.toLowerCase().endsWith('.pdf')) {
    return <Notice>缺少可核对的页码，请通过收件回执查看原件。</Notice>
  }
  return (
    <Preview
      doc={doc}
      area={area}
      locate={(x, y) => {
        const hit = units.find((u) => {
          const a = pageArea(u.location)
          const [l, t, w, h] = a.box
          return a.page === area.page && w * h < 1 && x >= l && x <= l + w && y >= t && y <= t + h
        })
        if (hit) go(hit)
      }}
      related={related}
      change={change}
      base={base}
      signal={ctx.signal}
      editable={false}
      lost={lost}
    />
  )
}
function RelatedDecision({
  entry,
  historical,
  save,
}: {
  entry: NonNullable<Result['relations']>[number]
  historical: boolean
  save: Save
}) {
  const [reason, update] = useState('')
  const decide = (decision: 'CONFIRMED' | 'REJECTED') => {
    if (!reason.trim() || historical || !entry.can_decide || entry.revision == null) return
    void save('/relations/' + entry.id + '/decisions', { decision, reason }, entry.revision)
  }
  const identity = entry.kind === 'IDENTITY'
  const labels = { CANDIDATE: '候选待核', CONFIRMED: '关联已确认', REJECTED: '关联已驳回' }
  return (
    <div className="mt-2 grid gap-2">
      <div>
        <Badge tone={entry.status === 'CONFIRMED' ? 'green' : 'amber'}>
          {labels[entry.status!]}
        </Badge>{' '}
        {entry.reason}
      </div>
      {!historical && entry.can_decide && (
        <details>
          <summary className={link}>{identity ? '核对身份关联' : '核对来源关联'}</summary>
          <label>
            关联核验依据
            <input
              maxLength={500}
              className="field mt-1"
              value={reason}
              onChange={(e) => update(e.target.value)}
            />
          </label>
          <div className="mt-2 flex gap-2 flex-wrap">
            {entry.status !== 'CONFIRMED' && (
              <Button disabled={!reason.trim()} onClick={() => decide('CONFIRMED')}>
                确认此关联
              </Button>
            )}
            {entry.status !== 'REJECTED' && (
              <Button disabled={!reason.trim()} onClick={() => decide('REJECTED')}>
                驳回此关联
              </Button>
            )}
          </div>
        </details>
      )}
    </div>
  )
}
function History({ review }: { review: Review }) {
  if (!review.history?.length) return null
  return (
    <details>
      <summary className={link}>建议与决定历史 · {review.history.length}</summary>
      {review.history.map((h, i) => (
        <div key={i} className="mt-2 border-l-2 pl-2 border-line">
          <p>
            {reviewNames[h.action] || '复核记录'} · {h.author} · {showDate(h.created_at)}
          </p>
          <p className="whitespace-pre-wrap">{h.text}</p>
          <p className="text-muted">{h.reason}</p>
        </div>
      ))}
    </details>
  )
}
function ReviewEditor({ review: r, file, save }: { review: Review; file: FileOption; save: Save }) {
  const proposal =
    r.status === 'SUGGESTED'
      ? [...r.history].reverse().find((h) => h.action === 'SUGGESTIONS')
      : undefined
  const [text, edit] = useState(proposal?.text || '')
  const [reason, setReason] = useState('')
  const path = '/reviews/' + r.id + '/'
  const action = (name: string, body = {}) => void save(path + name, body, r.revision)
  const decision = (choice: string) =>
    action('decisions', { decision: choice, reason, ...(text.trim() && { text }) })
  if (['ACCEPT', 'REJECT', 'RESOLVED'].includes(r.status)) return null
  return (
    <div className="grid gap-3 border-y border-line py-3">
      {file.can_review &&
        (r.mine ? (
          <Button onClick={() => action('release')}>释放复核</Button>
        ) : r.claimed_by ? (
          <p className="text-muted">其他成员已领取。</p>
        ) : (
          <Button onClick={() => action('claim')}>领取复核</Button>
        ))}
      {(r.mine || (file.can_decide && !r.claimed_by)) && (
        <>
          {proposal && (
            <p className="text-muted">已载入 {proposal.author} 的建议。请核实后再采纳。</p>
          )}
          <label>
            修改建议或补录原文
            <textarea
              className="field mt-1"
              maxLength={8000}
              value={text}
              onChange={(e) => edit(e.target.value)}
            />
          </label>
          <label>
            复核依据
            <input
              className="field mt-1"
              maxLength={500}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
          </label>
          <div className="flex flex-wrap gap-2">
            {r.mine && file.can_review && (
              <Button
                disabled={!text.trim() || !reason.trim()}
                onClick={() => action('suggestions', { text, reason })}
              >
                提交建议
              </Button>
            )}
            {file.can_decide && (
              <>
                <Button disabled={!reason.trim()} tone="primary" onClick={() => decision('ACCEPT')}>
                  采纳
                </Button>
                <Button disabled={!reason.trim()} onClick={() => decision('RETURN')}>
                  退回
                </Button>
                <Button disabled={!reason.trim()} onClick={() => decision('SUPPLEMENT')}>
                  待补
                </Button>
                <Button disabled={!reason.trim()} onClick={() => decision('REJECT')}>
                  驳回
                </Button>
              </>
            )}
          </div>
          <small className="text-muted">核定后仍需分别处理材料纳入、拆分和事实确认。</small>
        </>
      )}
    </div>
  )
}
