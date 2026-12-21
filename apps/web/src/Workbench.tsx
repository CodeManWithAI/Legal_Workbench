import { Brand, Button, Badge, Heading, Notice, Empty } from './ui'
import { initial, type Filters, type Listing, type Session } from './api'

import { useState } from 'react'
import { Usage } from './Usage'
import { CaseEditor, RecycleCase } from './CaseForm'
import { DetailsView } from './DetailsView'
import { type Details, type Options, type Open } from './case-api'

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
  const [restoring, setRestoring] = useState<Listing['items'][number]>()
  const ctx = { user, options, signal, open }
  const home = () => open('/cases')
  const usage = new URLSearchParams(location.search).get('view') === 'usage'
  const trash = !!list && new URLSearchParams(location.search).get('view') === 'trash'
  const listPath = usage ? '/cases?view=usage' : trash ? '/cases?view=trash' : '/cases'
  const usagePath = (id?: string) => (id ? '/cases/' + id : '/cases') + '?view=usage'
  const nav = (active: boolean) =>
    'flex min-h-11 w-full items-center gap-3 rounded-lg px-3 font-bold ' +
    (active ? 'bg-white text-pine' : 'hover:bg-white/10')
  return (
    <div className="min-h-screen lg:pl-56">
      <aside className="flex items-center justify-between bg-pine px-5 py-4 text-white lg:fixed lg:inset-y-0 lg:left-0 lg:w-56 lg:flex-col lg:items-stretch lg:justify-start lg:px-3 lg:py-7">
        <button aria-label="案轴首页" className="ml-2 text-left" onClick={home}>
          <Brand />
        </button>
        <nav aria-label="主导航" className="lg:mt-10">
          <div className="hidden px-3 pb-2 tracking-widest text-[#a5bdb8] lg:block">业务</div>
          <button onClick={home} aria-current={!usage ? 'page' : undefined} className={nav(!usage)}>
            <svg
              width="18"
              height="18"
              viewBox="0 0 20 20"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.5"
              aria-hidden="true"
            >
              <path d="M2 5h6l2 2h8v9H2zM2 9h16" />
            </svg>
            我的案件
          </button>
          <button
            aria-current={usage ? 'page' : undefined}
            className={nav(usage)}
            onClick={() => open(usagePath(detail?.item.id))}
          >
            <svg
              width="18"
              height="18"
              viewBox="0 0 20 20"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.5"
              aria-hidden="true"
            >
              <path d="M2 17h16M4 14V9m6 5V3m6 11V6" />
            </svg>
            成本与用量
          </button>
        </nav>
        <div className="mt-auto hidden border-t border-[#405b55] px-2 pt-5 text-[#bfd5cf] lg:block">
          {user.firm_name}
        </div>
      </aside>
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-line bg-paper px-5 py-4 md:px-8">
        <span className="text-muted">{user.firm_name}</span>
        <div className="flex items-center gap-3">
          <span className="grid size-8 place-items-center rounded-full bg-[#d5e9e4] font-bold text-teal">
            {user.display_name[0]}
          </span>
          {user.display_name}
          <span className="text-muted">{user.role}</span>
          <button className="ml-2 border-l border-line pl-4 font-medium text-teal" onClick={logout}>
            退出登录
          </button>
        </div>
      </header>
      <main className="mx-auto max-w-[1420px] p-5 md:p-8">
        {!list && (
          <button className="mb-6 text-teal" onClick={() => open(listPath)}>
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
        {list && (
          <>
            <Heading
              title={usage ? '成本与用量' : trash ? '案件回收站' : '我的案件'}
              sub={(usage ? '选择案名查看用量 · 当前可见 ' : trash ? '仅显示本人主办的案件 · ' : '当前可见 ') + list.total + ' 宗案件'}
              action={
                trash ? <Button onClick={home}>← 返回我的案件</Button> :
                !usage && options.can_create && (
                  <div className="flex gap-3">
                    <Button onClick={() => open('/cases?view=trash')}>回收站</Button>
                    <Button tone="primary" onClick={() => setCreating(true)}>新建案件</Button>
                  </div>
                )
              }
            />
            {restoring && <RecycleCase restore ctx={ctx} item={restoring} close={() => setRestoring(undefined)} />}
            {creating && <CaseEditor ctx={ctx} close={() => setCreating(false)} />}
            <section className="overflow-hidden rounded-xl border border-line bg-paper">
              <form
                className="flex flex-wrap items-center gap-3 border-b border-line p-4"
                onSubmit={(e) => {
                  e.preventDefault()
                  const f = new FormData(e.currentTarget)
                  open(listPath, { ...initial, ...Object.fromEntries(f) })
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
                {!trash && <select
                  className="field w-auto"
                  name="status"
                  aria-label="案件状态"
                  defaultValue={filters.status}
                >
                  <option value="">全部状态</option>
                  <option>办理中</option>
                </select>}
                <Button type="submit" tone="primary">
                  查询
                </Button>
                <Button onClick={() => open(listPath)}>重置</Button>
              </form>
              {!list.items.length ? (
                <div className="p-5">
                  <Empty>
                    {filters.q || filters.status || filters.case_type || filters.cursor
                      ? '没有符合条件的案件'
                      : trash ? '回收站为空' : '暂无可访问案件'}
                  </Empty>
                </div>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left">
                    <thead className="bg-[#edf3f0] text-muted">
                      <tr>
                        {['案号 / 案名', '类型', '阶段', '主办', '状态', trash ? '操作' : '当前权限'].map((h) => (
                          <th key={h}>{h}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {list.items.map((c) => (
                        <tr className="border-t border-line bg-white hover:bg-[#f8fbfa]" key={c.id}>
                          <td className="min-w-56">
                            {trash ? <strong>{c.title}</strong> : <button
                              className="text-left font-bold text-teal hover:underline"
                              onClick={() => open(usage ? usagePath(c.id) : '/cases/' + c.id)}
                            >
                              {c.title}
                            </button>}
                            <div className="mt-1 text-xs text-muted">{c.case_no}</div>
                          </td>
                          <td data-label="案件类型">{c.case_type}</td>
                          <td data-label="诉讼阶段">{c.stage}</td>
                          <td data-label="主办律师">{c.lead_name}</td>
                          <td data-label="状态">
                            <Badge tone={trash ? 'neutral' : 'green'}>{c.status}</Badge>
                          </td>
                          <td data-label={trash ? '操作' : '当前权限'}>
                            {trash && c.actions.includes('restore')
                              ? <Button onClick={() => setRestoring(c)}>恢复案件</Button>
                              : c.permission}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              {(filters.cursor || list.next_cursor) && (
                <div className="flex justify-end gap-3 p-3">
                  {filters.cursor && (
                    <Button onClick={() => open(listPath, { ...filters, cursor: undefined })}>
                      回到首页
                    </Button>
                  )}
                  {list.next_cursor && (
                    <Button
                      onClick={() => open(listPath, { ...filters, cursor: list.next_cursor! })}
                    >
                      下一页
                    </Button>
                  )}
                </div>
              )}
            </section>
          </>
        )}
      </main>
    </div>
  )
}
