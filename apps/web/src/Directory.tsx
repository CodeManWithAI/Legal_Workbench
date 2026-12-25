import { useEffect, useRef, useState } from 'react'
import { api, Failure, type PlanProgress } from './api'
import { write } from './intake-api'
import { card, link, type Group, type Props } from './organize'
import { positionLabel, type Position } from './parsing'
import { Button, Notice, Section } from './ui'

type Source = {
  item: string
  id: string
  revision: number
  location: Position
  text: string
  risks: string[]
  included: string | null
  eligible: boolean
}
type Suggestion = Omit<Group, 'units'> & {
  basis: string[]
  refs: Source[]
  model: boolean
  omitted?: boolean
}
type FileInfo = {
  name: string
  revision: number
  file_version_id: string
  source_revision: number
  run_id: string
}
type Plan = {
  groups: Suggestion[]
  files: Record<string, FileInfo>
  gaps: string[]
  versions: string[]
}
type Options = Pick<Props, 'ctx' | 'base' | 'data' | 'busy' | 'can' | 'go'> & {
  focus: string
  reload: () => Promise<void>
  lost: () => void
  apply: (groups: Group[]) => void
  blocked: boolean
  existing: Group[]
}

type Generating = { started: number; count: number; progress?: PlanProgress }
type BatchProgress = { done: number; total: number }

function DirectoryProgress({ task }: { task: Generating }) {
  const [seconds, setSeconds] = useState(0)
  useEffect(() => {
    const timer = window.setInterval(() => {
      setSeconds(Math.floor((performance.now() - task.started) / 1000))
    }, 1000)
    return () => window.clearInterval(timer)
  }, [task.started])
  const p = task.progress
  const titles = ['核对材料', '比较主题', '整理分组', '复查版本']
  const step = p?.stage === 'verify' ? 3 : p?.stage === 'group' ? 2 : p ? 1 : 0
  const detail = p?.stage === 'compare'
    ? `正在比较相似材料 · ${p.done ? "已比较 " + p.done + " 组，" : ""}共 ${p.total} 组`
    : p?.stage === 'verify' && p.total
      ? `已复查 ${p.done} / ${p.total} 份材料`
      : p?.stage === 'group' ? '正在合并相似内容并提取摘要'
      : p?.stage === 'verify' ? '正在核对权限和材料版本'
      : `正在整理 ${task.count} 份材料`
  return (
    <div className="rounded-xl border border-line bg-canvas p-4 text-sm" data-directory-progress>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <strong role="status" className="text-teal">{detail}</strong>
        <span className="text-xs tabular-nums text-muted">已用时 {Math.floor(seconds / 60)}:{String(seconds % 60).padStart(2, '0')}</span>
      </div>
      <div className="my-3 grid grid-cols-4 gap-1.5" role="progressbar"
        aria-label="证据目录草稿整理进度" aria-valuetext={detail}>
        {titles.map((title, i) => (
          <div key={title} className="grid gap-1.5">
            <div className={'h-1.5 overflow-hidden rounded-full ' + (i < step ? 'bg-teal' : 'bg-line')}>
              {i === step && <div className="directory-running h-full rounded-full bg-teal" />}
            </div>
            <span className={'text-xs ' + (i === step ? 'font-bold text-teal' : 'text-muted')}>{title}</span>
          </div>
        ))}
      </div>
      <p className="text-xs text-muted">首次加载本地模型可能需要几分钟，请保留此页面，无需重复点击。</p>
    </div>
  )
}

export function Directory({
  ctx,
  base,
  data,
  busy,
  can,
  go,
  focus,
  reload,
  lost,
  apply,
  blocked,
  existing,
}: Options) {
  const docs = data.items.filter((d) => d.actions.includes('edit_split'))
  const [mode, modeTo] = useState('case')
  const [picked, pick] = useState<string[]>([])
  const [plan, show] = useState<Plan>()
  const [pending, wait] = useState(false)
  const [generating, track] = useState<Generating>()
  const [batching, setBatching] = useState<BatchProgress>()
  const [message, tell] = useState('')
  const [reason, why] = useState('')
  const [prior, remember] = useState<Suggestion[][]>([])
  const request = useRef<AbortController | null>(null)
  const keys = useRef(new Map<string, string>())
  useEffect(() => () => request.current?.abort(), [])
  if (!docs.length || !ctx.options.document_parsing) return null
  const current = docs.find((d) => d.id === focus) || docs[0]
  const groups = plan?.groups || []
  const refs = groups.filter((g) => !g.omitted).flatMap((g) => g.refs)
  const ready = refs.filter((r) => r.included)
  const open = refs.filter((r) => !r.included && r.eligible)
  const locked = pending || busy
  function change(next: Suggestion[]) {
    if (!plan) return
    remember([...prior.slice(-9), groups])
    show({ ...plan, groups: next })
  }
  function edit(i: number, part: Partial<Suggestion>) {
    if (plan) show({ ...plan, groups: groups.map((g, j) => (i === j ? { ...g, ...part } : g)) })
  }
  async function perform(fn: (signal: AbortSignal) => Promise<void>) {
    if (locked) return
    request.current = new AbortController()
    const signal = AbortSignal.any([ctx.signal, request.current.signal])
    wait(true)
    tell('')
    try {
      await fn(signal)
    } catch (e) {
      if (signal.aborted) return
      if (e instanceof Failure && [401, 403, 404, 412].includes(e.status)) {
        show(undefined)
        lost()
        return
      }
      tell(e instanceof Error ? e.message : '未能完成，请核对后重试。')
    } finally {
      if (!signal.aborted) {
        wait(false)
        track(undefined)
        setBatching(undefined)
      }
    }
  }
  function generate() {
    const ids = plan
      ? docs.filter((d) => !plan.files[d.id]).map((d) => d.id)
      : mode === 'case'
        ? []
        : mode === 'single'
          ? [current.id]
          : picked
    if (plan && !ids.length) {
      tell('本次范围内没有新的材料。')
      return
    }
    void perform(async (signal) => {
      track({ started: performance.now(), count: ids.length || docs.length })
      const next = await api<Plan>(base + '/parsing/plan', {
        signal,
        token: ctx.user.csrf_token,
        planProgress: (progress) => {
          if (!signal.aborted) track((task) => task && { ...task, progress })
        },
        body: { scope: plan ? 'selection' : mode, items: ids },
      })
      if (signal.aborted) return
      if (plan)
        show({
          files: { ...plan.files, ...next.files },
          groups: [...groups, ...next.groups],
          gaps: [...new Set([...plan.gaps, ...next.gaps])],
          versions: [...plan.versions, ...next.versions],
        })
      else show(next)
      remember([])
    })
  }
  async function includeItem(item: string, sourcePlan: Plan, signal: AbortSignal) {
    const { revision, name, ...file } = sourcePlan.files[item]
    const selected = sourcePlan.groups
      .filter((g) => !g.omitted)
      .flatMap((g) => g.refs)
      .filter((r) => r.item === item && !r.included && r.eligible)
      .map(({ id, revision }) => ({ id, revision }))
    const body = { ...file, reason, selected }
    const signature = JSON.stringify([item, revision, body])
    const key = keys.current.get(signature) || crypto.randomUUID()
    keys.current.set(signature, key)
    const result = await write<{ versions: Record<string, string>; item_revision: number }>(
      ctx,
      base + '/organization/items/' + item + '/batch-reviews',
      body,
      revision,
      key,
    )
    if (signal.aborted) return sourcePlan
    const next = sourcePlan.groups.map((g) => ({
      ...g,
      refs: g.refs.map((r) =>
        r.item === item && result.versions[r.id] ? { ...r, included: result.versions[r.id] } : r,
      ),
    }))
    return {
      ...sourcePlan,
      groups: next,
      files: { ...sourcePlan.files, [item]: { ...file, name, revision: result.item_revision } },
    }
  }

  function include(item: string) {
    if (!plan) return
    void perform(async (signal) => {
      const next = await includeItem(item, plan, signal)
      if (signal.aborted) return
      show(next)
      remember([])
      why('')
      tell(next.files[item].name + ' · 已核验并纳入，尚未生成正式条目。')
      await reload()
    })
  }

  function includeAll(arrange = false) {
    if (!plan || !open.length) return
    const items = [...new Set(open.map((r) => r.item))]
    void perform(async (signal) => {
      let next = plan
      for (const [index, item] of items.entries()) {
        if (signal.aborted) return
        setBatching({ done: index, total: items.length })
        next = await includeItem(item, next, signal)
      }
      if (signal.aborted) return
      setBatching({ done: items.length, total: items.length })
      show(next)
      remember([])
      why('')
      if (arrange) {
        const selected = next.groups
          .filter((g) => !g.omitted)
          .map(({ title, category, tags, summary, purpose, refs }) => ({
            title,
            category,
            tags,
            summary,
            purpose,
            units: refs.map((r) => r.included!).filter(Boolean),
          }))
          .filter((g) => g.title.trim() && g.units.length)
        apply(selected)
        show(undefined)
        tell('已自动编排并生成证据条目草稿，请核对后确认。')
      } else {
        tell('已批量核验并纳入 ' + open.length + ' 处普通原文，尚未生成正式条目。')
      }
      await reload()
    })
  }
  const chosen = groups.filter((g) => !g.omitted)
  const existingRefs = new Set(existing.flatMap((g) => g.units))
  const conflict = ready.some((r) => existingRefs.has(r.included!))
  const overflow =
    chosen.length +
      existing.filter(
        (g) => g.units.length || g.title || g.category || g.tags || g.summary || g.purpose,
      ).length >
    50
  const valid =
    !conflict &&
    !overflow &&
    chosen.length > 0 &&
    chosen.length <= 50 &&
    chosen.every((g) => g.title.trim() && g.refs.length <= 100 && g.refs.every((r) => r.included))
  return (
    <Section
      title="证据目录草稿"
      sub="先看建议，再逐件核验。原件保持只读，正式条目需要律师另行确认。"
    >
      <fieldset disabled={locked} className="grid gap-3 min-w-0">
        {message && <p role="status" className="text-sm">{message}</p>}
        {!plan && (
          <>
            <div className="flex gap-3 items-center flex-wrap">
              <select
                className="field max-w-sm"
                aria-label="整理范围"
                value={mode}
                onChange={(e) => modeTo(e.target.value)}
              >
                <option value="case">全案 · {docs.length} 份可编排材料</option>
                <option value="selection">选中材料 · {picked.length} 份</option>
                <option value="single">当前单件 · {current.original_name}</option>
              </select>
              <Button
                tone="primary"
                disabled={mode === 'selection' && !picked.length}
                onClick={generate}
              >
                {generating ? '正在整理草稿…' : 'AI 一键整理草稿'}
              </Button>
              {mode === 'single' && <small>可从顶部「办理材料」切换当前件。</small>}
              <small>本地处理 · 不外发</small>
            </div>
            {generating && <DirectoryProgress task={generating} />}
            {mode === 'selection' && (
              <div className="max-h-48 overflow-auto grid gap-2">
                {docs.map((d) => (
                  <label key={d.id}>
                    <input
                      type="checkbox"
                      checked={picked.includes(d.id)}
                      onChange={(e) =>
                        pick(
                          e.target.checked ? [...picked, d.id] : picked.filter((i) => i !== d.id),
                        )
                      }
                    />{' '}
                    {d.original_name} · {d.receipt_no}
                  </label>
                ))}
              </div>
            )}
          </>
        )}
        {plan && (
          <>
            <div className="flex flex-wrap gap-3 items-center">
              <strong>
                建议 {groups.length} 组 · 已选 {chosen.length} 组
              </strong>
              <span>
                已纳入 {ready.length} 处 · 普通待核 {open.length} 处 · 需单独核对{' '}
                {refs.length - ready.length - open.length} 处
              </span>
              <Button onClick={generate}>{generating ? '正在追加材料…' : '追加其余可编排材料'}</Button>
              <button
                className={link}
                onClick={() => {
                  if (window.confirm('放弃本次未保存的建议和修改？已核验的记录会保留。')) {
                    show(undefined)
                    remember([])
                    tell('')
                    why('')
                  }
                }}
              >
                放弃建议
              </button>
            </div>
            {generating && <DirectoryProgress task={generating} />}
            <small>追加会包含当前范围外的其他可编排材料，仅在本地处理。</small>
            <small>
              {plan.versions.length
                ? '本地 BGE-M3 比较相似材料与主题，每批最多 120 组，每组取前 1000 字。'
                : '未获得模型结果，仅展示本地规则建议。'}{' '}
              分组按标题和聊天重叠判断，摘要为原文节选。此预览尚未保存，离开案件前请保存草稿。
            </small>
            {groups.length === 0 && (
              <Notice>当前没有可新增的分组，请检查解析进度、已有草稿及正式条目。</Notice>
            )}
            {plan.gaps.length > 0 && (
              <Notice>
                {plan.gaps.map((s, i) => (
                  <p key={i}>{s}</p>
                ))}
              </Notice>
            )}
            {prior.length > 0 && (
              <button
                className={link + ' text-left'}
                onClick={() => {
                  show({ ...plan, groups: prior[prior.length - 1] })
                  remember(prior.slice(0, -1))
                }}
              >
                撤销上次建议调整
              </button>
            )}
            {groups.map((g, i) => (
              <article key={i} className={card}>
                <div className="flex gap-3 items-center flex-wrap">
                  <label>
                    <input
                      type="checkbox"
                      checked={!g.omitted}
                      onChange={() => edit(i, { omitted: !g.omitted })}
                    />{' '}
                    建议 {i + 1} · {g.refs.length} 处
                  </label>
                  <small>
                    {g.model ? '本地模型辅助' : '本地规则'} · {g.basis.join(' · ')}
                  </small>
                  {i > 0 && (
                    <>
                      <button
                        className={link}
                        onClick={() =>
                          change([
                            ...groups.slice(0, i - 1),
                            g,
                            groups[i - 1],
                            ...groups.slice(i + 1),
                          ])
                        }
                      >
                        上移建议
                      </button>
                      <button
                        className={link}
                        disabled={g.omitted || groups[i - 1].omitted}
                        onClick={() => {
                          const a = groups[i - 1]
                          change([
                            ...groups.slice(0, i - 1),
                            {
                              ...a,
                              refs: [...a.refs, ...g.refs],
                              basis: ['人工归并，沿用上一组字段，请复核摘要与用途'],
                            },
                            ...groups.slice(i + 1),
                          ])
                        }}
                      >
                        归入上一建议
                      </button>
                    </>
                  )}
                </div>
                {!g.omitted && (
                  <>
                    <div className="grid md:grid-cols-3 gap-2">
                      {(['title', 'category', 'tags'] as const).map((k, n) => (
                        <label key={k}>
                          {['建议名称', '分类', '标签'][n]}
                          <input
                            className="field"
                            aria-label={['建议名称 ', '建议分类 ', '建议标签 '][n] + (i + 1)}
                            maxLength={160}
                            value={g[k]}
                            onChange={(e) => edit(i, { [k]: e.target.value })}
                          />
                        </label>
                      ))}
                    </div>
                    <div className="grid md:grid-cols-2 gap-2">
                      {(['summary', 'purpose'] as const).map((k, n) => (
                        <label key={k}>
                          {['摘要', '拟证明事项'][n]}
                          <textarea
                            className="field"
                            maxLength={500}
                            value={g[k] || ''}
                            onChange={(e) => edit(i, { [k]: e.target.value })}
                          />
                        </label>
                      ))}
                    </div>
                    {g.refs.map((r, j) => (
                      <div key={r.id} className="border-t border-line pt-2 grid gap-1">
                        <div className="flex flex-wrap gap-3 text-sm">
                          <button
                            className={link}
                            onClick={() =>
                              go(r.item, {
                                page: 1,
                                box: [0, 0, 1, 1],
                                location: r.location,
                                quote: r.text,
                              })
                            }
                          >
                            {plan.files[r.item].name} · {positionLabel(r.location)}
                          </button>
                          <span className={r.included || r.eligible ? 'text-muted' : 'text-rust'}>
                            {r.included
                              ? '已纳入'
                              : r.eligible
                                ? '普通待核'
                                : '需单独核对 · ' + (r.risks.join('、') || '请到解析与复核处理')}
                          </span>
                          {j > 0 && (
                            <button
                              className={link}
                              onClick={() =>
                                change([
                                  ...groups.slice(0, i),
                                  {
                                    ...g,
                                    refs: g.refs.slice(0, j),
                                    summary: '',
                                    purpose: '',
                                    basis: ['人工拆分，请补充摘要与用途'],
                                  },
                                  {
                                    ...g,
                                    refs: g.refs.slice(j),
                                    summary: '',
                                    purpose: '',
                                    basis: ['人工拆分，请补充摘要与用途'],
                                  },
                                  ...groups.slice(i + 1),
                                ])
                              }
                            >
                              从这里拆分
                            </button>
                          )}
                          <button
                            className={link}
                            onClick={() =>
                              change(
                                groups.map((a, k) =>
                                  i !== k
                                    ? a
                                    : g.refs.length === 1
                                      ? { ...g, omitted: true }
                                      : {
                                          ...g,
                                          refs: g.refs.filter((x) => x !== r),
                                          summary: '',
                                          purpose: '',
                                          basis: ['已改动引用，请补充摘要与用途'],
                                        },
                                ),
                              )
                            }
                          >
                            移出本次范围
                          </button>
                        </div>
                        <p className="whitespace-pre-wrap">{r.text}</p>
                      </div>
                    ))}
                  </>
                )}
              </article>
            ))}
            {open.length > 0 && (
              <>
                {open.length > 5000 && <Notice>每件每次最多核验 5000 处，请分批选择。</Notice>}
                <label>
                  本件核验依据
                  <input
                    className="field"
                    maxLength={500}
                    value={reason}
                    onChange={(e) => why(e.target.value)}
                  />
                </label>
                <div className="flex gap-2 flex-wrap">
                  {[...new Set(open.map((r) => r.item))].map((id) =>
                    can([id], 'verify_material') ? (
                      <Button
                        key={id}
                        disabled={!reason.trim() || open.filter((r) => r.item === id).length > 5000}
                        onClick={() => include(id)}
                      >
                        核验并纳入 · {plan.files[id].name}（
                        {open.filter((r) => r.item === id).length} 处）
                      </Button>
                    ) : (
                      <span key={id}>请有核验权的律师处理 {plan.files[id].name}</span>
                    ),
                  )}
                </div>
                {open.length > 0 && (
                  <div className="flex gap-2 items-center flex-wrap">
                    <Button
                      tone="primary"
                      disabled={!reason.trim() || !!batching}
                      onClick={includeAll}
                    >
                      {batching
                        ? `正在批量纳入 ${batching.done} / ${batching.total} 件`
                        : `一键核验并纳入普通内容（${open.length} 处）`}
                    </Button>
                    <small className="text-muted">仅处理普通、可核验原文，疑点和缺口仍需单独处理。</small>
                    <Button
                      disabled={!reason.trim() || !!batching}
                      onClick={() => includeAll(true)}
                    >
                      {batching ? '正在自动编排…' : 'AI 自动编排并生成证据条目草稿'}
                    </Button>
                  </div>
                )}
              </>
            )}
            {conflict && (
              <Notice>
                已选范围与下方人工编排重复。请取消重复建议或从下方移除重复引用，已有编辑不会被覆盖。
              </Notice>
            )}
            {overflow || chosen.some((g) => g.refs.length > 100) ? (
              <Notice>单稿最多 50 组，单组最多 100 处，请分批选取或拆分。</Notice>
            ) : null}
            {refs.length > ready.length + open.length && (
              <Notice>疑点请单独核对，或先移出本次范围。核验按钮仅处理所选普通原文。</Notice>
            )}
            {blocked && <Notice>已打开在办稿。请先新建空白草稿，避免覆盖在办稿。</Notice>}
            <div>
              <Button
                tone="primary"
                disabled={!valid || blocked}
                onClick={() => {
                  apply(
                    chosen.map(({ title, category, tags, summary, purpose, refs }) => ({
                      title,
                      category,
                      tags,
                      summary,
                      purpose,
                      units: refs.map((r) => r.included!),
                    })),
                  )
                  show(undefined)
                  remember([])
                  tell('已带入下方编排区，请核对并保存或提交复核。')
                  why('')
                }}
              >
                将所选组带入编排区
              </Button>
            </div>
          </>
        )}
      </fieldset>
      {pending && !generating && <p role="status">正在核验并纳入所选内容…</p>}
    </Section>
  )
}
