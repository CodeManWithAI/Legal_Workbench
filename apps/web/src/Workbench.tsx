import { Brand, Button, Badge, Heading, Section, Empty } from './ui'
import { initial, type Filters, type Listing, type Session, type Matter } from './api'

type Props = {
  user: Session
  list?: Listing
  detail?: Matter
  missing?: boolean
  filters: Filters
  logout: () => void
  open: (path: string, filters?: Filters) => void
}

export function Workbench({ user, list, detail, missing, logout, filters, open }: Props) {
  const home = () => open('/cases')
  return (
    <div className="min-h-screen lg:pl-56">
      <aside className="flex items-center justify-between bg-pine px-5 py-4 text-white lg:fixed lg:inset-y-0 lg:left-0 lg:w-56 lg:flex-col lg:items-stretch lg:justify-start lg:px-3 lg:py-7">
        <button aria-label="案轴首页" className="ml-2 text-left" onClick={home}>
          <Brand />
        </button>
        <nav aria-label="主导航" className="lg:mt-10">
          <div className="hidden px-3 pb-2 tracking-widest text-[#a5bdb8] lg:block">业务</div>
          <button
            onClick={home}
            aria-current="page"
            className="flex min-h-11 w-full items-center gap-3 rounded-lg bg-white px-3 font-bold text-pine"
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
              <path d="M2 5h6l2 2h8v9H2zM2 9h16" />
            </svg>
            我的案件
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
          <button className="mb-6 text-teal" onClick={home}>
            ← 返回我的案件
          </button>
        )}
        {missing && <Empty>案件不存在或不可见</Empty>}
        {detail && (
          <>
            <Heading
              title={detail.title}
              sub={detail.case_no}
              action={<Badge tone="green">{detail.status}</Badge>}
            />
            <Section title="案件概览" action={<Badge>{detail.permission}</Badge>}>
              <dl className="grid gap-y-7 border-t border-line py-6 sm:grid-cols-2 lg:grid-cols-3">
                {[
                  ['内部案号', detail.case_no],
                  ['案件类型', detail.case_type],
                  ['诉讼阶段', detail.stage],
                  ['主办律师', detail.lead_name],
                  ['具体案由', detail.cause],
                  ['代理方', detail.represented_party],
                ].map(([name, value]) => (
                  <div key={name}>
                    <dt className="mb-2 text-muted">{name}</dt>
                    <dd className="font-medium">{value || <Badge tone="amber">待确认</Badge>}</dd>
                  </div>
                ))}
              </dl>
            </Section>
          </>
        )}
        {list && (
          <>
            <Heading title="我的案件" sub={'当前可见 ' + list.total + ' 宗案件'} />
            <section className="overflow-hidden rounded-xl border border-line bg-paper">
              <form
                className="flex flex-wrap items-center gap-3 border-b border-line p-4"
                onSubmit={(e) => {
                  e.preventDefault()
                  const f = new FormData(e.currentTarget)
                  open('/cases', { ...initial, ...Object.fromEntries(f) })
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
                  <option>民事诉讼</option>
                </select>
                <select
                  className="field w-auto"
                  name="status"
                  aria-label="案件状态"
                  defaultValue={filters.status}
                >
                  <option value="">全部状态</option>
                  <option>办理中</option>
                </select>
                <Button type="submit" tone="primary">
                  查询
                </Button>
                <Button onClick={home}>重置</Button>
              </form>
              {!list.items.length ? (
                <div className="p-5">
                  <Empty>
                    {filters.q || filters.status || filters.case_type || filters.cursor
                      ? '没有符合条件的案件'
                      : '暂无可访问案件'}
                  </Empty>
                </div>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left">
                    <thead className="bg-[#edf3f0] text-muted">
                      <tr>
                        {['案号 / 案名', '类型', '阶段', '主办', '状态', '当前权限'].map((h) => (
                          <th key={h}>{h}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {list.items.map((c) => (
                        <tr className="border-t border-line bg-white hover:bg-[#f8fbfa]" key={c.id}>
                          <td className="min-w-56">
                            <button
                              className="text-left font-bold text-teal hover:underline"
                              onClick={() => open('/cases/' + c.id)}
                            >
                              {c.title}
                            </button>
                            <div className="mt-1 text-xs text-muted">{c.case_no}</div>
                          </td>
                          <td data-label="案件类型">{c.case_type}</td>
                          <td data-label="诉讼阶段">{c.stage}</td>
                          <td data-label="主办律师">{c.lead_name}</td>
                          <td data-label="状态">
                            <Badge tone="green">{c.status}</Badge>
                          </td>
                          <td data-label="当前权限">{c.permission}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              {(filters.cursor || list.next_cursor) && (
                <div className="flex justify-end gap-3 p-3">
                  {filters.cursor && (
                    <Button onClick={() => open('/cases', { ...filters, cursor: undefined })}>
                      回到首页
                    </Button>
                  )}
                  {list.next_cursor && (
                    <Button onClick={() => open('/cases', { ...filters, cursor: list.next_cursor! })}>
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
