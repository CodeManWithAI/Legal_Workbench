import { useEngines } from './ParsingSettings'
import { Desk } from './ReviewDesk'
import { inPage, media } from './parsing'
import { Preview } from './Preview'
import { ParsedSource } from './ParsedSource'
import { full } from './organize'
import { useEffect, useRef, useState } from 'react'
import { showDate } from './case-api'
import { link } from './organize'
import { active, inputOf, runStates, type Health, type Run } from './parsing'
import { useParsing, type Props, type Action } from './useParsing'
import { Badge, Button, Empty, Notice, Section } from './ui'
import { ParseReviews } from './ParseReviews'

const actions = {
  cancel: '取消解析',
  resume: '恢复解析',
  retry: '重试失败范围',
  reparse: '重新解析',
}
const reportLabels: Record<string, string> = {
  CLOUD_FAILED: '外部解析未完成',
  CLOUD_DENIED: '外发授权已失效',
  CLOUD_EMPTY: '外部服务未返回可定位文字',
  LOCAL_PRIVATE: '发现敏感线索，已留在本地',
  OFFICE_DISAGREEMENT: '文档结构与云端识别有差异',
  UNCOVERED: '未覆盖片段',
  CHAT_MISSING: '缺失聊天附件',
  CHAT_REFERENCE: '附件引用待核',
  CHAT_RECALL: '消息已撤回',
  CHAT_TIME: '消息时间待核',
  CHAT_CONTEXT: '聊天上下文待核',
  CHAT_CONTENT: '缺少正文',
  PAGE_SEQUENCE: '页码不连续或疑似缺页',
  EMPTY_PAGE: '空白页待核',
  BLUR: '图像清晰度偏低',
  FIELD_CONFLICT: '关键字段不一致',
  READ_ORDER: '阅读顺序待核',
  INCOMPLETE: '正文或表格不完整',
  HANDWRITING_CHECK: '手写待核',
  OCR_UNCERTAIN: '文字识别待核',
  FRAME_REVIEW: '画面文字待核',
  FRAME_EMPTY: '关键帧缺少可核对文字',
  ASR_EMPTY: '缺少转写结果',
  OVERLAP: '多人同时发言',
  SPEAKER_UNKNOWN: '说话人待核',
  SPEECH_UNCERTAIN: '发言不清',
  LANGUAGE_CHECK: '方言或语种待核',
  QUIET_AUDIO: '音量过低',
  BACKGROUND_NOISE: '背景干扰',
  SILENT_AUDIO: '无声片段',
  NO_AUDIO_TRACK: '视频无音轨',
  TIMEOUT: '处理超时',
  DECODE_FAILED: '媒体读取失败',
  CHAT_VERSION: '导出格式待适配',
  STATEMENT_CONTINUATION: '流水可能跨行',
  STATEMENT_REVIEW: '流水字段待核',
  STATEMENT_REPEAT: '重复流水',
  CHAT_SCHEMA: '消息信息不全',
  CHAT_DUPLICATE: '消息顺序待核',
  WORD_EMBEDDED: '需核对嵌入内容',
  PDF_ENCODING: '文字层异常',
  DOC_MAPPING: '旧版文档位置待核',
  CHAT_ATTACHMENT: '附件待补',
  MISSING_PAGE: '疑似缺页',
  DUPLICATE: '重复材料',
  CHAT_GAP: '消息断档',
  LOW_CONFIDENCE: '识别结果需核对',
  LOW_QUALITY: '清晰度不足',
  MISSING_ATTACHMENT: '缺少附件',
  MISSING_MEDIA: '缺少音视频',
  FAILED: '未能处理',
  OCR_REQUIRED: '需要识别图片',
  OCR_UNAVAILABLE: '图片识别暂不可用',
  ASR_UNAVAILABLE: '语音转写暂不可用',
  UNAVAILABLE: '暂无法识别',
  GAP: '缺少上下文',
}
function Dashboard({ h, batch, toggle }: { h: Health; batch: boolean; toggle?: () => void }) {
  return (
    <Section
      title="材料健康报告"
      sub={batch ? '本次解析批次' : '本案可见范围'}
      action={toggle && <Button onClick={toggle}>{batch ? '查看全案' : '仅看当前批次'}</Button>}
    >
      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-5">
        {[
          ['材料', h.total],
          ['完成', h.complete],
          ['部分完成', h.partial],
          ['失败', h.failed],
          ['待复核项', h.pending],
        ].map(([name, count]) => (
          <div className="rounded-lg bg-paper px-4 py-3" key={name}>
            <dt className="text-muted">{name}</dt>
            <dd className="mt-1 text-xl font-bold tabular-nums">{count}</dd>
          </div>
        ))}
      </dl>
      <div className="mt-3 flex flex-wrap gap-2">
        {h.issues.map((v) => (
          <Badge key={v.code} tone="amber">
            {reportLabels[v.code] || '需核对'} · {v.count} 项
          </Badge>
        ))}
      </div>
      <p className="text-muted text-xs">
        这里只统计材料处理情况。未覆盖内容仍需核查，人工补录单独记录。
      </p>
    </Section>
  )
}
function Progress({ run }: { run?: Run }) {
  if (!run) return <Badge>尚未解析</Badge>
  return (
    <span className="flex flex-wrap items-center gap-2 text-xs tabular-nums">
      <Badge
        tone={run.status === 'SUCCEEDED' ? 'green' : run.status === 'FAILED' ? 'red' : 'amber'}
      >
        {runStates[run.status] || '状态待核'}
      </Badge>
      {run.profile && run.profile !== 'local-v1' && (
        <span>{run.profile.startsWith('mineru-') ? 'MinerU' : '千问 Omni'}
          {run.profile.endsWith('-hybrid') ? ' · 按需增强' : ' · 优先使用'}</span>
      )}
      {run.total > 0 ? (
        <>
          <progress className="w-16 accent-teal" value={run.done} max={run.total} />
          {run.done} / {run.total} 段
        </>
      ) : (
        active(run) && '正在清点'
      )}
      {run.status === 'BLOCKED' && (
        <span className="text-rust">
          {run.reason === 'TOOL_UNAVAILABLE'
            ? '本机解析工具暂不可用，请在工具恢复后继续。已完成的片段会保留。'
            : '原授权或材料状态已变化，请由主办重新核对后发起解析。'}
        </span>
      )}
      {run.failed > 0 && <span className="text-rust">{run.failed} 段未完成</span>}
    </span>
  )
}
export function Parsing(props: Props) {
  const { ctx, base, docs, lost } = props
  const {
    snapshot,
    freeze,
    busy,
    error,
    message,
    selected,
    version,
    batch,
    setBatch,
    marked,
    setMarked,
    compare,
    setCompare,
    plan,
    setPlan,
    choose,
    reload,
    save,
    targetUnit,
  } = useParsing(props)
  const routing = !plan?.action || plan.action === 'reparse'
  const engines = useEngines(ctx.user.membership_id,
    plan?.inputs.map(i => snapshot?.opts.items.find(f => f.item_id === i.item_id)) ?? [],
    JSON.stringify([plan?.inputs, plan?.run?.id]))
  useEffect(() => { if (!plan) engines.reset() }, [plan])
  const [source, setSource] = useState<HTMLDivElement | null>(null)
  const [footerActions, setActions] = useState<HTMLDivElement | null>(null)
  const [text, search] = useState('')
  const [status, filter] = useState('')
  const [receipt, setReceipt] = useState('')
  const [pending, setPending] = useState<string[]>([])
  const [area, setArea] = useState(full)
  const [locked, lock] = useState(false)
  const [ack, acknowledge] = useState('')
  const desk = useRef<HTMLFieldSetElement>(null)
  const dirty = useRef(false)
  useEffect(() => {
    function leave(e: BeforeUnloadEvent) {
      if (dirty.current || locked) {
        e.preventDefault()
        e.returnValue = true
      }
    }
    function guard(e: MouseEvent) {
      const button = (e.target as HTMLElement).closest('button,a')
      if (!button || desk.current?.contains(button)) return
      if (locked || (dirty.current && !confirm('当前材料有未保存的修改，确定离开？'))) {
        e.preventDefault()
        e.stopPropagation()
      }
    }
    window.addEventListener('beforeunload', leave)
    document.addEventListener('click', guard, true)
    return () => {
      window.removeEventListener('beforeunload', leave)
      document.removeEventListener('click', guard, true)
    }
  }, [locked])
  useEffect(() => {
    setArea(full)
    dirty.current = false
  }, [selected, version])
  useEffect(() => {
    if (message.startsWith('已保存')) dirty.current = false
  }, [message])
  useEffect(() => {
    const row = desk.current?.querySelector('[aria-current=true]')
    const pane = row?.closest('aside')
    if (row && pane) {
      const a = row.getBoundingClientRect(),
        b = pane.getBoundingClientRect()
      if (a.bottom > b.bottom) pane.scrollTop += a.bottom - b.bottom
      else if (a.top < b.top) pane.scrollTop += a.top - b.top
    }
  }, [selected, snapshot?.opts.items.length])
  if (error)
    return (
      <Notice tone="red">
        {error}　<Button onClick={reload}>重新查询</Button>
      </Notice>
    )
  if (!snapshot) return <p role="status">正在核对解析权限…</p>
  const { opts, health, old } = snapshot
  const file = opts.items.find((i) => i.item_id === selected)
  const doc = docs.find((d) => d.id === selected && d.file_version_id === file?.file_version_id)
  const run =
    snapshot.run?.item_id === selected && (!version || snapshot.run.id === version)
      ? snapshot.run
      : undefined
  const canStart = opts.enabled && opts.can_start
  const eligible = opts.items.filter((i) => canStart && i.can_start)
  const refs = new Map(docs.map((d) => [d.id, d]))
  const queue = opts.items.filter((i) => {
    const d = refs.get(i.item_id)
    return (
      (i.name + ' ' + (d?.receipt_no || '') + ' ' + (d?.category || ''))
        .toLowerCase()
        .includes(text.trim().toLowerCase()) &&
      (!receipt || receipt === d?.submission_id) &&
      (!status ||
        (status === 'pending'
          ? pending.includes(i.item_id)
          : status === (i.runs[0]?.status || 'new')))
    )
  })
  const pos = queue.findIndex((i) => i.item_id === selected)
  const next = queue[pos + 1]
  const prev = queue[pos - 1]
  function open(id: string, version = '', unit = '') {
    if (selected === id && !version && !unit && run?.id === file?.runs[0]?.id) return
    if (locked || (dirty.current && !confirm('当前材料有未保存的修改，确定切换并放弃？'))) return
    dirty.current = false
    acknowledge('')
    choose(id, version, unit)
  }
  const atEnd = pos === queue.length - 1 && pos >= 0
  const scope = eligible.filter((i) => queue.includes(i))
  const chosen = scope.filter((i) => marked.includes(i.item_id))
  const planItems = plan?.inputs.map((i) => opts.items.find((f) => f.item_id === i.item_id))
  const outdated =
    plan?.inputs.some((input, n) => {
      const entry = planItems?.[n]
      return (
        !entry ||
        !canStart ||
        (!plan.action && !entry.can_start) ||
        JSON.stringify(input) !== JSON.stringify(inputOf(entry))
      )
    }) ||
    (plan?.run &&
      (plan.run.id !== run?.id || plan.run.revision !== run.revision || !run.can_control))
  function submit() {
    if (!plan || outdated || (routing && engines.blocked)) return
    if (plan.action && plan.run) {
      void save(
        '/runs/' + plan.run.id + '/' + plan.action,
        plan.action === 'reparse' ? engines.request : plan.parts ? { parts: plan.parts } : {},
        plan.run.revision,
      )
    } else void save('/batches', { items: plan.inputs, ...engines.request })
  }
  function control(action: Action, parts?: string[]) {
    if (file && run) setPlan({ inputs: [inputOf(file)], run, action, parts })
  }
  return (
    <fieldset
      ref={desk}
      onInput={(e) => {
        const input = e.target
        if (
          input instanceof HTMLTextAreaElement ||
          (input instanceof HTMLInputElement &&
            input.type === 'text' &&
            !!input.closest('[aria-label="整理与核验"]'))
        )
          dirty.current = true
      }}
      disabled={busy}
      className="grid gap-4 min-w-0"
    >
      {!opts.enabled && <Notice>自动解析已停用，已有结果可按权限回看。</Notice>}
      {message && (
        <p role="status" className="text-teal">
          {message}
        </p>
      )}
      {plan && (
        <Confirmation
          title={plan.action ? actions[plan.action] : '解析预览'}
          cancel={() => setPlan(undefined)}
          submit={submit}
          disabled={!!outdated || busy || (routing && engines.blocked)}
          action={plan.action ? '确认' + actions[plan.action] : '开始解析'}
        >
          {routing ? engines.preview : <p>{file?.name}</p>}
          {!!plan.parts?.length && <p>仅重试未完成的 {plan.parts.length} 段。</p>}
          {plan.action === 'cancel' ? (
            <p>停止后保留已处理的片段和用量记录。</p>
          ) : (
            <>
              {!routing && <p>将沿用原任务的处理范围。</p>}
              <p className="text-muted text-sm">请对照原件核查疑点，未识别处可补录。</p>
              {plan.action === 'reparse' && (
                <p>
                  本次会重新处理整件材料，生成新版本。旧版的自动结果、人工补录与核定记录保留供对比。
                </p>
              )}
            </>
          )}
          {outdated && <Notice>材料状态已变化，请关闭后重新选择。</Notice>}
        </Confirmation>
      )}
      <Desk
        name={file?.name || ''}
        controls={setSource}
        fallback={
          doc &&
          (!run || !(run.units.length || run.issues.length)) &&
          (inPage(doc.original_name) ? (
            <Preview
              key={doc.file_version_id}
              doc={doc}
              area={area}
              change={setArea}
              base={base}
              signal={ctx.signal}
              editable={false}
              lost={lost}
            />
          ) : media(doc.original_name) ? (
            <ParsedSource doc={doc} base={base} ctx={ctx} lost={lost} />
          ) : (
            <Notice>暂无可定位的段落。请在回执中查看原件。</Notice>
          ))
        }
        footer={
          <>
            <Button disabled={!prev || locked} onClick={() => open(prev.item_id)}>
              上一件
            </Button>
            <span className="tabular-nums text-muted">
              {pos < 0 ? '筛选外' : pos + 1} / {queue.length}
            </span>
            <Button disabled={!next || locked} onClick={() => open(next.item_id)}>
              下一件
            </Button>
            {atEnd && (
              <span className="text-xs text-muted">
                已到末件 · {batch ? '批次' : '全案'}待复核 {health.pending} 项
              </span>
            )}
            {pending.length > 0 && (
              <button
                className={link}
                disabled={locked}
                onClick={() => {
                  search('')
                  setReceipt('')
                  filter('pending')
                  open(pending[0])
                }}
              >
                返回留疑材料 · {pending.length}
              </button>
            )}
            <div className="ml-auto" ref={setActions} />
            {ack && (
              <span className="basis-full text-teal" role="status">
                {ack}
              </span>
            )}
          </>
        }
        list={
          <fieldset disabled={locked} className="grid gap-3 min-w-0">
            <div className="flex items-center justify-between flex-wrap gap-1">
              <h2 className="font-bold">材料 · {queue.length}</h2>
              <button className={link} onClick={reload}>
                刷新进度
              </button>
            </div>
            <span className="text-xs text-muted">
              {batch ? '当前批次' : '全案可见'}待复核 {health.pending} 项
            </span>
            <input
              type="search"
              className="field"
              placeholder="文件名、分类或回执号"
              aria-label="搜索审阅材料"
              value={text}
              onChange={(e) => search(e.target.value)}
            />
            <select
              className="field"
              aria-label="收件批次"
              value={receipt}
              onChange={(e) => setReceipt(e.target.value)}
            >
              <option value="">全部批次</option>
              {[
                ...new Map(
                  opts.items
                    .map((i) => refs.get(i.item_id))
                    .filter((d) => !!d)
                    .map((d) => [d.submission_id, d.receipt_no]),
                ).entries(),
              ].map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
            <select
              className="field"
              aria-label="解析状态"
              value={status}
              onChange={(e) => filter(e.target.value)}
            >
              <option value="">全部状态</option>
              <option value="pending">本次留疑</option>
              {Array.from(new Set(opts.items.map((i) => i.runs[0]?.status || 'new'))).map((k) => (
                <option key={k} value={k}>
                  {runStates[k] || '尚未解析'}
                </option>
              ))}
            </select>
            {canStart && scope.length > 0 && (
              <div className="flex flex-wrap gap-3 items-center border-b border-line pb-3 mb-2">
                <label className="flex gap-2 items-center">
                  <input
                    type="checkbox"
                    checked={chosen.length === scope.length}
                    onChange={(e) => setMarked(e.target.checked ? scope.map((i) => i.item_id) : [])}
                  />
                  全选待解析材料
                </label>
                {chosen.length > 100 && <Notice>一次最多解析 100 件，请减少选择。</Notice>}
                <Button
                  tone="primary"
                  disabled={!chosen.length || chosen.length > 100}
                  onClick={() => setPlan({ inputs: chosen.map(inputOf) })}
                >
                  预览解析 · {chosen.length} 件
                </Button>
              </div>
            )}
            {!opts.items.length && <Empty>暂无可见材料。请先在收件中核对来源。</Empty>}
            <div className="divide-y divide-line">
              {!queue.length && opts.items.length > 0 && <p>暂无匹配材料</p>}
              {queue.map((i) => (
                <div
                  key={i.item_id}
                  className={
                    'flex items-center gap-3 px-3 rounded-lg ' +
                    (selected === i.item_id ? 'bg-canvas' : 'hover:bg-paper')
                  }
                >
                  {eligible.includes(i) && (
                    <input
                      type="checkbox"
                      aria-label={'选择 ' + i.name}
                      checked={marked.includes(i.item_id)}
                      onChange={(e) =>
                        setMarked(
                          e.target.checked
                            ? [...marked, i.item_id]
                            : marked.filter((id) => id !== i.item_id),
                        )
                      }
                    />
                  )}
                  <button
                    className="flex-1 min-w-0 flex flex-wrap gap-2 items-center text-left py-3"
                    aria-current={selected === i.item_id}
                    onClick={() => open(i.item_id)}
                  >
                    <span className={'w-full break-all ' + link}>{i.name}</span>
                    <Progress run={i.runs[0]} />
                  </button>
                </div>
              ))}
            </div>
          </fieldset>
        }
      >
        {file && doc && (
          <Section
            title={file.name}
            sub={doc.receipt_no}
            action={
              <Button
                disabled={locked}
                onClick={() => {
                  if (!dirty.current || confirm('当前材料有未保存的修改，确定离开？'))
                    ctx.open(base + '?tab=证据收件&batch=' + doc.submission_id)
                }}
              >
                返回回执
              </Button>
            }
          >
            {!run && <p className="text-muted">尚无解析记录。</p>}
            {run && (
              <>
                <div className="flex flex-wrap gap-3 items-center">
                  <select
                    aria-label="解析版本"
                    className="field !w-auto max-w-full"
                    value={run.id}
                    disabled={locked}
                    onChange={(e) => open(selected, e.target.value)}
                  >
                    {file.runs.map((r, i) => (
                      <option key={r.id} value={r.id}>
                        {i ? '历史版本' : '最新版本'} · {showDate(r.created_at)}
                      </option>
                    ))}
                  </select>
                  <Progress run={run} />
                  {run.previous_id && (
                    <Button onClick={() => setCompare(!compare)}>
                      {compare ? '结束比较' : '与上一版比较'}
                    </Button>
                  )}
                  {run.can_control && opts.enabled && file.runs[0]?.id === run.id && (
                    <>
                      {run.can_cancel && (
                        <Button onClick={() => control('cancel')}>取消解析</Button>
                      )}
                      {run.can_resume && (
                        <Button onClick={() => control('resume')}>恢复解析</Button>
                      )}
                      {run.can_retry && run.failed_parts.length > 0 && (
                        <Button onClick={() => control('retry', run.failed_parts)}>
                          重试失败范围
                        </Button>
                      )}
                      {run.can_reparse && (
                        <Button onClick={() => control('reparse')}>重新解析</Button>
                      )}
                    </>
                  )}
                </div>
                {run.failed_parts.length > 0 && (
                  <details className="mt-3">
                    <summary className="text-rust">
                      未完成范围 · {run.failed_parts.length} 段
                    </summary>
                    <div className="grid gap-2 mt-2">
                      {run.failed_parts.map((p, n) => (
                        <div key={p} className="flex flex-wrap items-center gap-3">
                          {/^[0-9]+$/.test(p) && file.ext === 'pdf'
                            ? '第 ' + p + ' 页'
                            : '未完成片段 ' + (n + 1)}
                          {run.can_retry && opts.enabled && file.runs[0]?.id === run.id && (
                            <Button onClick={() => control('retry', [p])}>只重试这一段</Button>
                          )}
                        </div>
                      ))}
                    </div>
                  </details>
                )}
                <ParseReviews
                  enabled={opts.enabled}
                  arrange={props.arrange}
                  key={run.id}
                  ctx={ctx}
                  base={base}
                  doc={doc}
                  run={run}
                  choose={open}
                  controls={{
                    source,
                    actions: footerActions,
                    freeze: (v) => {
                      freeze(v)
                      lock(v)
                    },
                    after: (id, keep) => {
                      dirty.current = false
                      setPending((list) => [
                        ...list.filter((k) => k !== selected),
                        ...(keep ? [selected] : []),
                      ])
                      if (next) choose(next.item_id)
                      else reload()
                      acknowledge(
                        file.name +
                          ' · 已核验并纳入 · 回执 ' +
                          id +
                          (keep ? ' · 仍有待核范围' : ''),
                      )
                    },
                  }}
                  target={targetUnit}
                  old={compare ? old : undefined}
                  file={file}
                  save={save}
                  lost={lost}
                />
              </>
            )}
          </Section>
        )}
      </Desk>
      <Dashboard
        h={health}
        batch={batch}
        toggle={run?.batch_id ? () => setBatch(!batch) : undefined}
      />
    </fieldset>
  )
}

function Confirmation({
  title,
  cancel,
  submit,
  disabled,
  action,
  children,
}: {
  title: string
  cancel: () => void
  submit: () => void
  disabled: boolean
  action: string
  children: React.ReactNode
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const modal = dialog.current!
    modal.showModal()
    return () => modal.close()
  }, [])
  return (
    <dialog
      ref={dialog}
      aria-label={title}
      onCancel={cancel}
      className="m-auto w-[min(28rem,95vw)] rounded-xl p-6 text-ink shadow-lg backdrop:bg-pine/45"
    >
      <div className="grid gap-4">
        <h3 className="font-editorial font-bold text-lg">{title}</h3>
        {children}
        <div className="flex flex-wrap gap-2 justify-end">
          <Button onClick={cancel}>关闭预览</Button>
          <Button onClick={submit} disabled={disabled} tone="primary">
            {action}
          </Button>
        </div>
      </div>
    </dialog>
  )
}
