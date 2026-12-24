import { lazy, Suspense } from 'react'
import { Button, Badge, Heading, Notice, Empty } from './ui'
import { initial, type Filters, type Listing, type Session } from './api'

import { Icon, Navigation } from './Navigation'
import { Summary, isLead, QueueList, type Slice, useQueue } from './Dashboard'
import { rememberList, lastList } from './list-memory'
import './desk.css'
import { useState, useLayoutEffect } from 'react'
import { Usage } from './Usage'
import { CaseEditor, RecycleCase } from './CaseForm'
import { DetailsView } from './DetailsView'
import { type Details, type Options, type Open } from './case-api'

const PackAdmin = lazy(() => import('./PackAdmin').then(module => ({ default: module.PackAdmin })))

type Props = {
  user: Session
  list?: Listing
  detail?: Details
  options: Options
  signal: AbortSignal
  notice: string
  missing?: boolean
  filters: Filters
  logout: () => void
  open: Open
}

export function Workbench({
  user,
  list,
  detail,
  missing,
  logout,
  filters,
  open,
  options,
  signal,
  notice,
}: Props) {
  const [creating, setCreating] = useState(false)
  const [deleting, setDeleting] = useState<Listing['items'][number]>()
  const [restoring, setRestoring] = useState<Listing['items'][number]>()
  const ctx = { user, options, signal, open }
  const home = () => open('/cases')
  const usage = new URLSearchParams(location.search).get('view') === 'usage'
  const trash = !!list && new URLSearchParams(location.search).get('view') === 'trash'
  const listPath = usage ? '/cases?view=usage' : trash ? '/cases?view=trash' : '/cases?view=list'
  const usagePath = (id?: string) => (id ? '/cases/' + id : '/cases') + '?view=usage'
  const view = new URLSearchParams(location.search).get('view')
  const packs = !!list && view === 'rule-packs' && options.pack_admin
  const tasks = !!list && view === 'tasks' && !!options.evidence_intake
  const dashboard =
    !!list && !view && !filters.q && !filters.status && !filters.case_type && !filters.cursor
  const previous = lastList(user)
  const [slice, setSlice] = useState<Slice>(dashboard && previous?.restore ? previous.slice : 'all')
  const queue = useQueue(ctx, dashboard || tasks ? list : undefined)
  const today = new Date().toLocaleDateString('zh-CN', {
    year: 'numeric',
    month: 'long',
    day: 'numeric',
    weekday: 'long',
  })
  const visible =
    list?.items.filter((c) => slice === 'all' || isLead(c) === (slice === 'lead')) ?? []
  const listUrl =
    usage || trash
      ? listPath
      : tasks
        ? '/cases?view=tasks'
        : dashboard
          ? '/cases'
          : '/cases?view=list'
  const back = () => {
    const prior = lastList(user)
    if (usage) return open('/cases?view=usage')
    if (!prior) return home()
    prior.restore = true
    open(prior.path, prior.filters)
  }
  useLayoutEffect(() => {
    if (!list) return
    const prior = lastList(user)
    if (prior?.restore && prior.path === listUrl) {
      setSlice(prior.slice)
      const y = prior.y
      requestAnimationFrame(() => {
        if (!signal.aborted) window.scrollTo(0, y)
      })
    } else window.scrollTo(0, 0)
    return rememberList(user, listUrl, filters, slice)
  }, [list])
  useLayoutEffect(() => {
    if (list) {
      const prior = lastList(user)
      if (prior) prior.slice = slice
    }
  }, [slice])
  return (
    <div className="desk">
      <Navigation ctx={ctx} detail={detail} logout={logout} back={back} />
      <main className="desk-main">
        {!list && (missing || usage) && (
          <button className="mb-5 text-teal" onClick={back}>
            {usage ? '← 选择其他案件' : '← 返回我的案件'}
          </button>
        )}
        {notice && (
          <div className="mb-5" role="status">
            <Notice>{notice}</Notice>
          </div>
        )}
        {missing && <Empty>案件不存在或不可见</Empty>}
        {detail &&
          (usage ? (
            <Usage key={detail.item.id} item={detail.item} ctx={ctx} />
          ) : (
            <DetailsView detail={detail} ctx={ctx} />
          ))}
        {packs && <Suspense fallback={<p role="status">加载规则包管理…</p>}>
          <PackAdmin ctx={ctx} />
        </Suspense>}
        {list && !packs && (
          <>
            <Heading
              title={
                dashboard
                  ? '工作首页'
                  : tasks
                    ? '办案任务'
                    : usage
                      ? '成本与用量'
                      : trash
                        ? '案件回收站'
                        : '我的案件'
              }
              sub={
                dashboard
                  ? today
                  : tasks
                    ? '按案件查看有权处理的补证与核查任务 · 本页 ' + list.items.length + ' 宗案件'
                    : (usage
                        ? '选择案名查看用量 · 当前可见 '
                        : trash
                          ? '仅显示本人主办的案件 · '
                          : '当前可见 ') +
                      list.total +
                      ' 宗案件'
              }
              action={
                trash ? (
                  <Button onClick={home}>← 返回我的案件</Button>
                ) : (
                  !usage &&
                  !tasks &&
                  options.can_create && (
                    <div className="flex gap-3">
                      {!dashboard && (
                        <Button onClick={() => open('/cases?view=trash')}>回收站</Button>
                      )}
                      <Button tone="primary" onClick={() => setCreating(true)}>
                        <Icon name="add" />
                        新建案件
                      </Button>
                    </div>
                  )
                )
              }
            />
            {deleting && (
              <RecycleCase ctx={ctx} item={deleting} close={() => setDeleting(undefined)} />
            )}
            {restoring && (
              <RecycleCase
                restore
                ctx={ctx}
                item={restoring}
                close={() => setRestoring(undefined)}
              />
            )}
            {creating && <CaseEditor ctx={ctx} close={() => setCreating(false)} />}
            {dashboard && (
              <Summary ctx={ctx} list={list} slice={slice} setSlice={setSlice} {...queue} />
            )}
            <div
              className={
                dashboard && queue.queue?.jobs.length && !queue.queue.failed ? 'desk-split' : ''
              }
            >
              <section
                id="matter-list"
                className="min-w-0 overflow-hidden rounded-xl border border-line bg-paper"
              >
                {dashboard && (
                  <div className="flex flex-wrap gap-3 px-5 pt-5 items-center">
                    <h2 className="font-editorial text-lg font-bold">我的案件</h2>
                    <span className="text-xs text-muted">
                      {slice === 'all'
                        ? '按建案时间倒序'
                        : slice === 'lead'
                          ? '我主办的'
                          : '我参与的'}{' '}
                      · 本页 {visible.length} 宗
                    </span>
                    <button className="ml-auto text-teal" onClick={() => open('/cases?view=list')}>
                      查看全部 →
                    </button>
                  </div>
                )}
                {tasks ? (
                  <QueueList ctx={ctx} {...queue} />
                ) : (
                  <>
                    <form
                      className="flex flex-wrap items-center gap-3 border-b border-line p-4"
                      onSubmit={(e) => {
                        e.preventDefault()
                        const f = new FormData(e.currentTarget)
                        open(usage || trash ? listPath : '/cases?view=list', {
                          ...initial,
                          ...Object.fromEntries(f),
                        })
                      }}
                    >
                      <input
                        aria-label="搜索案件"
                        className="field min-w-44 flex-1"
                        name="q"
                        defaultValue={filters.q}
                        placeholder="搜索案号或案名"
                        maxLength={120}
                      />
                      <select
                        className="field w-auto"
                        name="case_type"
                        aria-label="案件类型"
                        defaultValue={filters.case_type}
                      >
                        <option value="">全部类型</option>
                        {options.filters.map((t) => (
                          <option key={t}>{t}</option>
                        ))}
                      </select>
                      {!trash && (
                        <select
                          className="field w-auto"
                          name="status"
                          aria-label="案件状态"
                          defaultValue={filters.status}
                        >
                          <option value="">全部状态</option>
                          <option>办理中</option>
                        </select>
                      )}
                      <Button type="submit" tone="primary">
                        查询
                      </Button>
                      <Button onClick={() => open(listPath)}>重置</Button>
                    </form>
                    {!visible.length ? (
                      <div className="p-5">
                        <Empty>
                          {filters.q || filters.status || filters.case_type || filters.cursor
                            ? '没有符合条件的案件'
                            : slice !== 'all'
                              ? '本页没有此类案件'
                              : trash
                                ? '回收站为空'
                                : '暂无可访问案件'}
                        </Empty>
                      </div>
                    ) : (
                      <div className="overflow-x-auto">
                        <table className="w-full text-left">
                          <thead className="bg-[#f0f1f7] text-muted">
                            <tr>
                              {[
                                '案号 / 案名',
                                '类型',
                                '阶段',
                                '主办',
                                '状态',
                                trash ? '操作' : '当前权限',
                              ].map((h) => (
                                <th key={h}>{h}</th>
                              ))}
                            </tr>
                          </thead>
                          <tbody>
                            {visible.map((c) => (
                              <tr
                                className="border-t border-line bg-white hover:bg-[#fbfbff]"
                                key={c.id}
                              >
                                <td className="min-w-56">
                                  {trash ? (
                                    <strong>{c.title}</strong>
                                  ) : (
                                    <button
                                      className="text-left font-bold text-teal hover:underline"
                                      onClick={() =>
                                        open(usage ? usagePath(c.id) : '/cases/' + c.id)
                                      }
                                    >
                                      {c.title}
                                    </button>
                                  )}
                                  <div className="mt-1 text-xs text-muted">{c.case_no}</div>
                                </td>
                                <td data-label="案件类型">{c.case_type}</td>
                                <td data-label="诉讼阶段">{c.stage}</td>
                                <td data-label="主办律师">{c.lead_name}</td>
                                <td data-label="状态">
                                  <Badge tone={trash ? 'neutral' : 'green'}>{c.status}</Badge>
                                </td>
                                <td data-label={trash ? '操作' : '当前权限'}>
                                  {trash && c.actions.includes('restore') ? (
                                    <Button onClick={() => setRestoring(c)}>恢复案件</Button>
                                  ) : (
                                    <div className="flex flex-wrap items-center gap-x-3">
                                      <span>{c.permission}</span>
                                      {!usage && !trash && c.actions.includes('manage') && (
                                        <button type="button" className="min-h-10 text-rust hover:underline"
                                          onClick={() => setDeleting(c)}>删除案件</button>
                                      )}
                                    </div>
                                  )}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </>
                )}
                {(filters.cursor || list.next_cursor) && (
                  <div className="flex justify-end gap-3 p-3">
                    {filters.cursor && (
                      <Button
                        onClick={() =>
                          open(dashboard ? '/cases?view=list' : listUrl, {
                            ...filters,
                            cursor: undefined,
                          })
                        }
                      >
                        回到首页
                      </Button>
                    )}
                    {list.next_cursor && (
                      <Button
                        onClick={() =>
                          open(dashboard ? '/cases?view=list' : listUrl, {
                            ...filters,
                            cursor: list.next_cursor!,
                          })
                        }
                      >
                        下一页
                      </Button>
                    )}
                  </div>
                )}
              </section>
              {dashboard && !!queue.queue?.jobs.length && !queue.queue.failed && (
                <section className="min-w-0 overflow-hidden rounded-xl border border-line bg-paper">
                  <div className="flex items-center justify-between p-5 border-b border-line">
                    <h2 className="font-bold text-lg font-editorial">待办与核查</h2>
                    <button className="text-teal" onClick={() => open('/cases?view=tasks')}>
                      全部任务 →
                    </button>
                  </div>
                  <QueueList small ctx={ctx} {...queue} />
                </section>
              )}
            </div>
          </>
        )}
      </main>
    </div>
  )
}
