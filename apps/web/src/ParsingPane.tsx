import { useEffect, useRef } from 'react'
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
  const chosen = eligible.filter((i) => marked.includes(i.item_id))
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
    if (!plan || outdated) return
    if (plan.action && plan.run) {
      void save(
        '/runs/' + plan.run.id + '/' + plan.action,
        plan.parts ? { parts: plan.parts } : {},
        plan.run.revision,
      )
    } else void save('/batches', { items: plan.inputs, local_only: true })
  }
  function control(action: Action, parts?: string[]) {
    if (file && run) setPlan({ inputs: [inputOf(file)], run, action, parts })
  }
  return (
    <fieldset disabled={busy} className="grid gap-4 min-w-0">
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
          disabled={!!outdated || busy}
          action={plan.action ? '确认' + actions[plan.action] : '开始解析'}
        >
          <ul className="max-h-48 overflow-auto text-sm">
            {planItems?.map(
              (f) =>
                f && (
                  <li key={f.item_id} className="break-all py-1">
                    {f.name}
                  </li>
                ),
            )}
          </ul>
          {!!plan.parts?.length && <p>仅重试未完成的 {plan.parts.length} 段。</p>}
          {plan.action === 'cancel' ? (
            <p>停止后保留已处理的片段和用量记录。</p>
          ) : (
            <>
              <label className="flex gap-2 items-center">
                <input type="checkbox" checked disabled />
                仅使用本地处理 · {plan.inputs.length} 件
              </label>
              <p>
                预计外部服务费用 <strong className="text-teal">¥{opts.estimated_cost}</strong>
              </p>
              <p className="text-muted text-sm">
                需进一步识别的范围将在清点后显示。未能识别的片段可人工补录。
              </p>
              {plan.action === 'reparse' && <p>本次会重新处理整件材料，生成新版本。旧版的自动结果、人工补录与核定记录保留供对比。</p>}
            </>
          )}
          {outdated && <Notice>材料状态已变化，请关闭后重新选择。</Notice>}
        </Confirmation>
      )}
      <Section
        title="解析与复核"
        sub="选择已核对的材料，或打开一份文件回看处理记录。"
        action={<Button onClick={reload}>刷新进度</Button>}
      >
        {canStart && eligible.length > 0 && (
          <div className="flex flex-wrap gap-3 items-center border-b border-line pb-3 mb-2">
            <label className="flex gap-2 items-center">
              <input
                type="checkbox"
                checked={chosen.length === eligible.length}
                onChange={(e) => setMarked(e.target.checked ? eligible.map((i) => i.item_id) : [])}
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
        <div className="max-h-64 overflow-auto divide-y divide-line">
          {opts.items.map((i) => (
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
                onClick={() => choose(i.item_id)}
              >
                <span className={'flex-1 min-w-32 break-all ' + link}>{i.name}</span>
                <Progress run={i.runs[0]} />
              </button>
            </div>
          ))}
        </div>
      </Section>
      {file && doc && (
        <Section
          title={file.name}
          sub={doc.receipt_no}
          action={
            <Button onClick={() => ctx.open(base + '?tab=证据收件&batch=' + doc.submission_id)}>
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
                  onChange={(e) => choose(selected, e.target.value)}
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
                      <Button onClick={() => control('retry', run.failed_parts)}>重试失败范围</Button>
                    )}
                    {run.can_reparse && <Button onClick={() => control('reparse')}>重新解析</Button>}
                  </>
                )}
              </div>
              {run.actual_cost != null && (
                <details className="my-3 text-sm">
                  <summary className={link}>本件用量与费用</summary>
                  <p>
                    本地处理 {run.usage?.reduce((n, r) => n + r.calls, 0)} 次 · 预计外部费用 ¥
                    {run.estimated_cost}· 实际外部费用 ¥{run.actual_cost}
                  </p>
                </details>
              )}
              {run.failed_parts.length > 0 && (
                <details className="mt-3">
                  <summary className="text-rust">未完成范围 · {run.failed_parts.length} 段</summary>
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
                key={run.id}
                ctx={ctx}
                base={base}
                doc={doc}
                run={run}
                choose={choose}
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
