import { useEffect, useState } from 'react'
import { api, Failure } from './api'
import { hasIntakeGrant } from './case-api'
import type { Context, Details } from './case-api'
import type { Settings } from './intake-api'
import type { Data } from './organize'
import { caseProgress } from './case-progress'
import { Button, Notice } from './ui'

type Props = { ctx: Context; detail: Details }

async function progress({ ctx, detail }: Props, signal: AbortSignal) {
  const base = '/cases/' + detail.item.id
  if (!ctx.options.evidence_intake) return {}
  // 只获上传权的成员不读取材料库。无授权成员不自动发出会被拒绝的收件请求。
  if (!detail.library && !(await hasIntakeGrant(base, signal))) return {}
  const settings = await api<Settings>(base + '/intake-options', { signal })
  const work =
    detail.library && ctx.options.evidence_organization
      ? caseProgress(
          await api<Data>(base + '/organization/search', {
            signal,
            token: ctx.user.csrf_token,
            body: { view: 'workspace' },
          }),
        )
      : undefined
  return { work, tasks: settings.tasks, upload: settings.actions.includes('upload') }
}

type Progress = Awaited<ReturnType<typeof progress>>
const intake = '?tab=证据收件'
const library = '?tab=证据材料库&view='
const originals = library + '原始文件'
const ledger = library + '事实账本'
const entries = library + '证据条目'
const conflicts = library + '冲突核查'
const review = library + '解析与复核'
const arrange = library + '拆分与归并'

function nextStep({ work, tasks, upload }: Progress, manager: boolean, parsing: boolean) {
  if (work?.pending && manager)
    return ['核对收件来源', '打开回执', intake + '&batch=' + encodeURIComponent(work.batch)]
  if (tasks?.some((task) => task.state === 'open'))
    return ['跟进补证与核查任务', '查看任务', intake + '&tasks=open']
  if (work?.affected) return ['复查受影响的证据条目', '核对条目', entries]
  if (work?.conflicts) return ['跟进未处理的冲突', '查看冲突', conflicts]
  if (work?.entries) return ['对照证据条目，复核事实', '打开账本', ledger]
  if (work?.included && work.organize) return ['编排已纳入的原文片段', '整理草稿', arrange]
  if (work?.review && parsing)
    return [
      '对照原件，复核解析结果',
      '继续阅卷',
      review + '&item=' + encodeURIComponent(work.review),
    ]
  if (work?.total) return ['查阅本案材料', '查看原件', originals]
  if (upload) return ['登记本案收到的材料', '前往收件', intake]
  return ['查看本案团队分工与授权', '查看团队', '?tab=团队与权限']
}

export function CaseOverview({ ctx, detail }: Props) {
  const [stats, setStats] = useState<Progress>()
  const [failed, setFailed] = useState(false)
  const base = '/cases/' + detail.item.id
  const manager = detail.item.actions.includes('manage')
  const parsing = !!ctx.options.document_parsing
  const open = (query: string) => ctx.open(base + query)

  useEffect(() => {
    const controller = new AbortController()
    const signal = AbortSignal.any([controller.signal, ctx.signal])
    progress({ ctx, detail }, signal)
      .then((result) => {
        if (!signal.aborted) setStats(result)
      })
      .catch((error) => {
        if (signal.aborted) return
        if (error instanceof Failure && error.status === 401) return ctx.open('/cases')
        setFailed(true)
      })
    return () => controller.abort()
  }, [ctx.signal, detail])

  if (failed)
    return (
      <Notice>
        <div role="alert" className="flex items-center justify-between gap-2">
          无法读取办理进度，请重新核对本案权限。
          <Button onClick={() => ctx.open(base)}>重新加载</Button>
        </div>
      </Notice>
    )
  if (!stats) return <p role="status">正在读取本案办理进度…</p>

  const { work, tasks } = stats
  const [step, label, target] = nextStep(stats, manager, parsing)
  const metrics: [string, number, string, string][] = work
    ? [
        ['原始材料', work.total, '件', originals],
        ['有效证据条目', work.entries, '条', entries],
        ['律师已确认', work.confirmed, '项', ledger],
        ['未处理完的冲突', work.conflicts, '项', conflicts],
      ]
    : []
  const pending: [string, number, string][] = []
  if (work?.pending && manager)
    pending.push(['来源待核', work.pending, originals + '&filter=pending'])
  if (work?.affected) pending.push(['受影响条目', work.affected, entries])
  if (work?.conflicts) pending.push(['未处理完的冲突', work.conflicts, conflicts])
  if (tasks?.length) pending.push(['补证与核查任务', tasks.length, intake + '&tasks=open'])
  return (
    <section
      aria-label="办理进度"
      className="min-w-0 overflow-hidden rounded-xl border border-line bg-white shadow-sm"
    >
      <div className="p-5">
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="font-semibold text-lg">下一步</h2>
          <span>{step}</span>
          <div className="ml-auto">
            <Button tone="primary" onClick={() => open(target)}>
              {label} →
            </Button>
          </div>
        </div>
        {pending.map(([name, n, path]) => (
          <button
            key={name}
            className="mt-3 flex w-full items-center border-t border-line pt-3 text-left text-teal"
            onClick={() => open(path)}
          >
            {name}
            <span className="ml-auto">{n} ›</span>
          </button>
        ))}
      </div>
      {work && (
        <>
          <div className="grid grid-cols-2 md:grid-cols-4 border-y border-line divide-x divide-line">
            {metrics.map(([name, n, unit, path]) => (
              <button
                key={name}
                className="text-left px-5 py-4 hover:bg-paper text-muted text-sm"
                onClick={() => open(path)}
              >
                {name}
                <div>
                  <strong className="text-2xl text-ink mr-1">{n}</strong>
                  {unit}
                </div>
              </button>
            ))}
          </div>
          <details className="px-5 py-3 text-sm">
            <summary className="text-teal cursor-pointer">全部统计 · 本案可见范围</summary>
            <div className="flex flex-wrap gap-5 items-center py-3">
              <button className="text-teal" onClick={() => open(originals + '&filter=pending')}>
                来源待核 {work.pending} 件 ›
              </button>
              <button className="text-teal" onClick={() => open(originals + '&filter=checked')}>
                来源已核 {work.checked} 件 ›
              </button>
              <span>人工纳入 {work.included} 段</span>
              <span>受影响条目 {work.affected} 条</span>
              <span>已有事实版本的命题 {work.facts} 项</span>
              {parsing && work.review && (
                <button className="text-teal" onClick={() => open(review)}>
                  去复核 ›
                </button>
              )}
              {tasks && (
                <span>
                  补证与核查 · 待处理 {tasks.filter((t) => t.state === 'open').length} 项 · 待核验{' '}
                  {tasks.filter((t) => t.state !== 'open').length} 项
                </span>
              )}
            </div>
          </details>
        </>
      )}
    </section>
  )
}
