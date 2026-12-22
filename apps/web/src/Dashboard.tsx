import { useEffect, useState } from 'react'
import { api, Failure, type Listing, type Matter } from './api'
import type { Task } from './intake-api'
import { hasIntakeGrant, type Context } from './case-api'
import { Icon, type IconName } from './Navigation'
import { Empty, Notice } from './ui'

type Job = { item: Matter; task: Task }
type Queue = { jobs: Job[]; failed: boolean }
export function useQueue(ctx: Context, list?: Listing) {
  const [queue, setQueue] = useState<Queue>()
  const [revision, refresh] = useState(0)
  const { signal, options } = ctx
  useEffect(() => {
    if (!list || !options.evidence_intake) return
    const controller = new AbortController()
    const scope = AbortSignal.any([signal, controller.signal])
    const results: Job[][] = []
    let next = 0,
      failed = false
    // 只查询本页。授权范围由原收件接口确定，禁止将暂时失败显示成零。
    async function load(items: Matter[]) {
      while (next < items.length && !scope.aborted) {
        const i = next++,
          item = items[i]
        try {
          if (!isLead(item) && !(await hasIntakeGrant('/cases/' + item.id, scope, 'upload')))
            continue
          const { items: tasks } = await api<{ items: Task[] }>(
            '/cases/' + item.id + '/intake-tasks',
            { signal: scope },
          )
          results[i] = tasks.map((task) => ({ task, item }))
        } catch (e) {
          if (!(e instanceof Failure && e.status === 403)) failed = true
        }
      }
    }
    void Promise.all([load(list.items), load(list.items)]).then(() => {
      if (!scope.aborted) setQueue({ jobs: results.flat(), failed })
    })
    return () => controller.abort()
  }, [list, signal, options.evidence_intake, revision])
  return {
    queue,
    retry: () => {
      setQueue(undefined)
      refresh((n) => n + 1)
    },
  }
}

type QueueProps = ReturnType<typeof useQueue>
export function QueueList({
  ctx,
  queue,
  retry,
  small = false,
}: QueueProps & { ctx: Context; small?: boolean }) {
  if (!queue)
    return (
      <p role="status" className="p-5 text-muted">
        正在读取本页任务…
      </p>
    )
  if (queue.failed)
    return (
      <div className="p-4">
        <Notice>
          任务未能完整加载。
          <button className="underline" onClick={retry}>
            重新加载任务
          </button>
        </Notice>
      </div>
    )
  if (!queue.jobs.length)
    return (
      <div className="p-4">
        <Empty>本页暂无可见任务</Empty>
      </div>
    )
  return (
    <div className="desk-jobs">
      {queue.jobs.slice(0, small ? 4 : undefined).map(({ task, item }) => (
        <a
          key={task.id}
          href={'/cases/' + item.id + '?tab=证据收件&tasks=open'}
          onClick={(e) => {
            e.preventDefault()
            ctx.open(e.currentTarget.pathname + e.currentTarget.search)
          }}
        >
          <span className="job-dot" data-open={task.state === 'open'} />
          <div>
            <strong>{task.title}</strong>
            <div className="mt-1 text-xs text-muted">
              {item.title} · {task.state === 'open' ? '待处理' : '待核验'}
            </div>
          </div>
        </a>
      ))}
    </div>
  )
}

export type Slice = 'all' | 'lead' | 'member'
export const isLead = (c: Matter) => c.actions.includes('manage')
export function Summary({
  list,
  ctx,
  slice,
  setSlice,
  queue,
  retry,
}: QueueProps & { list: Listing; ctx: Context; slice: Slice; setSlice: (s: Slice) => void }) {
  const leads = list.items.filter(isLead).length
  const paged = list.total > list.items.length
  const unit = paged ? '本页' : ''
  const stats: [IconName, string, number | string, string, () => void, boolean][] = [
    [
      'cases',
      '可见案件',
      list.total,
      '宗',
      () => {
        setSlice('all')
        document.querySelector('#matter-list')?.scrollIntoView()
      },
      slice === 'all',
    ],
    ['overview', unit + '我主办的', leads, '宗', () => setSlice('lead'), slice === 'lead'],
    [
      'team',
      unit + '我参与的',
      list.items.length - leads,
      '宗',
      () => setSlice('member'),
      slice === 'member',
    ],
  ]
  if (ctx.options.evidence_intake)
    stats.push([
      'tasks',
      unit + '办案任务',
      queue?.failed ? '—' : (queue?.jobs.length ?? '…'),
      '项',
      () => ctx.open('/cases?view=tasks'),
      false,
    ])
  return (
    <>
      <div className="summary-grid">
        {stats.map(([icon, label, n, suffix, onClick, active]) => (
          <button
            key={label}
            className={'summary-stat ' + icon}
            aria-pressed={active}
            onClick={onClick}
          >
            <div className="stat-icon">
              <Icon name={icon} />
            </div>
            <div>
              <span>{label}</span>
              <div>
                <b>{n}</b> {suffix}
              </div>
            </div>
            <span className="stat-arrow" aria-hidden="true">
              ↗
            </span>
          </button>
        ))}
      </div>
      {queue?.failed && (
        <Notice>
          本页任务统计暂不可用。
          <button className="underline" onClick={retry}>
            重试统计
          </button>
        </Notice>
      )}
    </>
  )
}
