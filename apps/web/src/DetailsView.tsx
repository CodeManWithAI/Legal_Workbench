import { useState } from 'react'
import { Badge, Button, Empty, Heading, Section } from './ui'
import { Tabs, tabs } from './Controls'
import { type Context, type Details, type Entry, roleNames, showDate } from './case-api'
import { CaseEditor } from './CaseForm'
import { Team } from './Team'

const verbs: Record<string, string> = {
  create: '创建案件',
  edit: '编辑案件信息',
  grant: '授予上传权',
  revoke: '撤销上传权',
  remove: '移除成员',
  add: '添加成员',
  handover: '交接主办',
  confirm: '重新确认授权',
}
const fields: Record<string, string> = {
  title: '案名',
  case_type: '案件类型',
  goal: '客户目标',
  cause: '具体案由',
  stage: '诉讼阶段',
  represented_party: '代理方',
}

function Event({ event: e }: { event: Entry }) {
  const info = e.details
  const detail = [
    info.name,
    info.reason,
    info.fields?.map((f) => fields[f]).join('、'),
    info.until ? '有效期至 ' + showDate(info.until) : '',
    info.paused?.length ? '暂停 ' + info.paused.length + ' 项授权' : '',
    info.revoked?.length ? '撤销 ' + info.revoked.length + ' 项授权' : '',
  ]
    .filter(Boolean)
    .join(' · ')
  return (
    <li className="flex flex-wrap items-start justify-between gap-2 py-3.5">
      <div className="min-w-0">
        <p className="flex flex-wrap items-center gap-2">
          <strong>{e.actor_name}</strong>
          {e.action.startsWith('review-') ? '密码复核' : (verbs[e.action] ?? e.action)}
          {e.outcome === 'deny' && <Badge tone="red">已拒绝</Badge>}
        </p>
        {detail && <p className="mt-1 break-words text-muted">{detail}</p>}
        <details className="mt-1 text-xs text-muted">
          <summary>查看明细</summary>
          <p className="mt-2 break-all">
            操作身份 {roleNames[e.actor_role] ?? e.actor_role} ·{' '}
            {e.outcome === 'ok' ? '成功' : '未通过 ' + e.reason_code}
            {info.before ? ' · 版本 ' + info.before + ' → ' + info.after : ''}
          </p>
          {info.prior_grant_id && <p className="break-all">原授权 {info.prior_grant_id}</p>}
          <p className="break-all">请求号 {e.request_id}</p>
        </details>
      </div>
      <time className="text-xs text-muted">{showDate(e.occurred_at)}</time>
    </li>
  )
}

export function DetailsView({ ctx, detail }: { ctx: Context; detail: Details }) {
  const [editing, setEditing] = useState(false)
  const { item: m, members, tab, history } = detail
  const overview = tab === tabs[0]
  const path = '/cases/' + m.id
  const go = (name: string, cursor = '') =>
    ctx.open(
      path +
        '?tab=' +
        encodeURIComponent(name) +
        (cursor ? '&page=' + encodeURIComponent(cursor) : ''),
    )
  const edit = m.actions.includes('edit')
  const info = [
    ['内部案号', m.case_no],
    ['案件类型', m.case_type],
    ['诉讼阶段', m.stage],
    ['主办律师', m.lead_name],
    ['具体案由', m.cause],
    ['代理方', m.represented_party],
    ['客户目标', m.goal],
    ...(!overview
      ? [
          ['所属律所', ctx.user.firm_name],
          ['创建时间', showDate(m.created_at)],
        ]
      : []),
  ]
  return (
    <>
      <Heading
        title={m.title}
        sub={m.case_no + ' · ' + m.case_type + ' · ' + m.stage}
        action={
          <div className="flex items-center gap-3">
            <Badge tone="green">{m.status}</Badge>
            {edit && (
              <Button tone="primary" onClick={() => setEditing(true)}>
                编辑案件信息
              </Button>
            )}
          </div>
        }
      />
      <Tabs tab={tab} change={go} />
      <div className="grid min-w-0 gap-4">
        {(overview || tab === tabs[1]) && (
          <div className={'grid min-w-0 gap-4 ' + (overview ? 'xl:grid-cols-[2fr_1fr]' : '')}>
            <Section title="案件基本信息" action={<Badge>{m.permission}</Badge>}>
              <dl className="grid gap-6 border-t border-line pt-5 sm:grid-cols-2 lg:grid-cols-3">
                {info.map(([key, value]) => (
                  <div key={key} className={key === '客户目标' ? 'col-span-full' : ''}>
                    <dt className="mb-2 text-xs text-muted">{key}</dt>
                    <dd className="font-medium whitespace-pre-wrap break-words">
                      {value || <Badge tone="amber">待确认</Badge>}
                    </dd>
                  </div>
                ))}
              </dl>
            </Section>
            {overview && (
              <Section
                title="办案团队"
                action={
                  <button className="text-teal" onClick={() => go(tabs[2])}>
                    {members.length} 人 ›
                  </button>
                }
              >
                <ul className="grid gap-3 border-t border-line pt-4">
                  {members.map((p) => (
                    <li key={p.id} className="flex items-center justify-between gap-2">
                      <span>{p.display_name}</span>
                      <Badge tone={p.role === 'lead' ? 'green' : 'neutral'}>
                        {roleNames[p.role]}
                      </Badge>
                    </li>
                  ))}
                </ul>
              </Section>
            )}
          </div>
        )}
        {tab === tabs[2] && <Team detail={detail} ctx={ctx} />}
        {history && (
          <Section
            title={overview ? '最近操作' : '操作历史'}
            sub={edit ? '本案全部业务记录' : '只显示本人执行的操作'}
            action={
              overview ? (
                <button className="text-teal" onClick={() => go(tabs[3])}>
                  查看全部 ›
                </button>
              ) : (
                <Badge>{history.total} 条</Badge>
              )
            }
          >
            {history.items.length ? (
              <ol className="divide-y divide-line border-t border-line">
                {history.items.map((event) => (
                  <Event key={event.id} event={event} />
                ))}
              </ol>
            ) : (
              <Empty>暂无记录</Empty>
            )}
            {!overview && (
              <div className="flex justify-end gap-3">
                {detail.paged && <Button onClick={() => go(tabs[3])}>回到首页</Button>}
                {history.next_cursor && (
                  <Button onClick={() => go(tabs[3], history.next_cursor!)}>下一页</Button>
                )}
              </div>
            )}
          </Section>
        )}
      </div>
      {editing && <CaseEditor ctx={ctx} item={m} close={() => setEditing(false)} />}
    </>
  )
}
