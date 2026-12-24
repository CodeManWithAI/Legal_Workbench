import { RulePanel } from './CauseRules'
import { lazy, Suspense, useState } from 'react'
import { Badge, Button, Empty, Section } from './ui'
import { tabs } from './Controls'
import { CaseOverview } from './CaseOverview'
import { type Context, type Details, type Entry, roleNames, showDate } from './case-api'
import { CaseEditor, RecycleCase } from './CaseForm'
import { Library } from './Library'
import { Intake } from './Intake'
import { Team, permissions } from './Team'
import { CaseTasks } from './CaseTasks'
import { SemanticPolicy } from './SemanticPolicy'
import { AgentRuns } from './AgentRuns'
import { AgentPortal } from './AgentPortal'

const LegalResearch = lazy(() => import('./LegalResearch').then(m => ({ default: m.LegalResearch })))

const verbs: Record<string, string> = {
  legal_status: '查看法律检索状态',
  legal_preview: '预览法律检索条件',
  legal_confirm: '确认法律检索',
  legal_cancel: '取消法律检索预览',
  legal_balance: '核对北大法宝积分',
  legal_receipt: '查看法律检索回执',
  legal_citations: '登记或核验公开引用',
  org_reasoning_view: '查看要件矩阵',
  org_reasoning_create: '新建法律要件',
  org_reasoning_edit: '修订法律要件',
  org_reasoning_decision: '审核法律要件',
  org_reasoning_task: '派发要件补证任务',
  org_argument_options: '核对法律论证准备项',
  org_argument_plan: '预检法律论证范围',
  org_argument_draft: '保存人工论证草稿',
  org_argument_history: '查看法律论证历史',
  org_argument_start: '发起我方论证',
  org_argument_detail: '查看法律论证详情',
  org_argument_control: '调整法律论证运行状态',
  org_argument_source: '回查法律论证依据',
  org_argument_action: '转办论证问题',
  org_argument_disposition: '处理单项意见',
  org_argument_revision: '修订我方意见',
  org_argument_decision: '记录论证底稿决定',
  ai_submit: '提交测试任务',
  ai_resume: '继续处理任务',
  ai_cancel: '取消任务',
  ai_progress: '更新任务进度',
  ai_reject: '任务访问或操作',
  create: '创建案件',
  create_task: '派发补证任务',
  create_batch: '登记收件清单',
  upload_session: '申请传输会话',
  save_part: '接收分片',
  merge: '校验合并',
  submit: '提交收件',
  scan: '本机安全检查',
  original: '读取原件',
  organization: '整理材料',
  org_item: '回看材料记录',
  org_evidence_graph: '核查证据图谱',
  org_mining_view: '查看挖掘计划或结果',
  org_mining_start: '启动证据挖掘',
  org_mining_decision: '决定专项核查',
  org_mining_cancel: '取消证据挖掘',
  org_mining_review: '复核挖掘发现',
  org_mining_fact: '将挖掘发现送至事实账本',
  org_unit: '回看原文',
  org_annotate: '录入原文标注',
  org_review: '审核材料',
  org_draft: '新建拆分草稿',
  org_revise: '修订拆分草稿',
  org_draft_info: '回看草稿',
  org_decide: '拆分归并决定',
  org_withdraw: '撤销条目',
  org_entry: '回看证据条目',
  org_locate: '定位引用',
  org_propose: '建立待证命题',
  org_proposition: '回看命题',
  org_use: '登记证据用途',
  org_candidate: '提议事实',
  org_generate_facts: '生成事实候选',
  org_manual_fact: '手动新增事实候选',
  org_fact: '回看事实版本',
  org_verify: '核验事实',
  org_assess: '评估支持情况',
  org_origin: '提出来源分组',
  org_group: '核查来源',
  org_judge: '决定来源关系',
  parse_usage: '查看解析用量',
  semantic_policy: '更新语义辅助授权与限额',
  org_check_conflicts: '核查冲突线索',
  org_issue: '登记冲突',
  org_problem: '回看核查问题',
  org_resolve: '处理冲突',
  source_check: '核对来源',
  report_misfile: '报告误传',
  edit: '编辑案件信息',
  case_trash: '移入回收站',
  case_restore: '恢复案件',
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
  const task = e.action.startsWith('ai_')
  const detail = [
    info.name,
    info.permission === 'organize'
      ? '整理权'
      : info.permission === 'read_original'
        ? '原件查看权'
        : info.permission && permissions[info.permission] && info.permission !== 'upload'
          ? permissions[info.permission] + '权'
          : '',
    info.decision,
    info.state,
    info.reason,
    info.fields?.map((f) => fields[f]).join('、'),
    info.pack_count !== undefined ? '案由快照 · ' + info.pack_count + ' 个适用规则包' : '',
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
          <strong>
            {e.actor_role === 'system' ? (task ? '系统' : '本机检查服务') : e.actor_name}
          </strong>
          {e.action.startsWith('review-')
            ? '密码复核'
            : info.permission &&
                info.permission !== 'upload' &&
                ['grant', 'revoke'].includes(e.action)
              ? e.action === 'grant'
                ? '授予'
                : '撤销'
              : (verbs[e.action] ?? (task ? '任务记录' : e.action))}
          {e.outcome === 'deny' && <Badge tone="red">已拒绝</Badge>}
        </p>
        {!task && detail && <p className="mt-1 break-words text-muted">{detail}</p>}
        <details className="mt-1 text-xs text-muted">
          <summary>查看明细</summary>
          <p className="mt-2 break-all">
            操作身份{' '}
            {e.actor_role === 'system' ? '系统' : (roleNames[e.actor_role] ?? e.actor_role)} ·{' '}
            {e.outcome === 'ok' ? '成功' : task ? '未通过' : '未通过 ' + e.reason_code}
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
  const [deleting, setDeleting] = useState(false)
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
      {overview || tab === tabs[1] ? (
        <header className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
            <h1 className="min-w-0 font-editorial text-2xl font-extrabold break-words">
              {m.title}
            </h1>
            <Badge tone="green">{m.status}</Badge>
            <span className="text-muted">
              {m.case_type} · {m.stage} · 主办 {m.lead_name}
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            {overview && (
              <button className="text-teal" onClick={() => go(tabs[1])}>
                查看案件资料 ›
              </button>
            )}
            {m.actions.includes('manage') && (
              <details className="relative">
                <summary className="text-muted cursor-pointer p-2">更多</summary>
                <button
                  className="absolute right-0 z-10 w-32 rounded-lg bg-white border border-line shadow-sm min-h-11 text-rust hover:underline"
                  onClick={() => setDeleting(true)}
                >
                  删除案件
                </button>
              </details>
            )}
            {edit && <Button onClick={() => setEditing(true)}>编辑案件信息</Button>}
          </div>
        </header>
      ) : (
        <h1 className="sr-only">{m.title}</h1>
      )}
      {tab === tabs[5] &&
        (ctx.options.evidence_intake && ctx.options.evidence_organization && detail.library ? (
          <Library ctx={ctx} item={m} />
        ) : (
          <Section title="暂无材料库权限">请由主办授权查看原件。</Section>
        ))}
      {tab === '智能体运行' && ctx.options.agent_lab && m.actions.includes('manage') &&
        <AgentRuns key={ctx.user.membership_id + path} ctx={ctx} path={path} />}
      {tab === '智能体运行' && !ctx.options.agent_lab && (
        import.meta.env.VITE_AGENT_PORTAL && m.actions.includes('manage')
          ? <AgentPortal key={ctx.user.membership_id + path} ctx={ctx} />
          : <Section title="当前不可用">此入口仅供日常工作台在任主办进入独立演练。</Section>
      )}
      {tab === '法律检索' &&
        (ctx.options.legal_research && m.actions.includes('manage') ? (
          <Suspense fallback={<p role="status">正在载入法律检索…</p>}>
            <LegalResearch key={ctx.user.membership_id + path} ctx={ctx} path={path} />
          </Suspense>
        ) : (
          <Section title="当前不可用">此功能仅供启用法律检索的在任主办使用。</Section>
        ))}
      <div className="grid min-w-0 gap-4">
        {overview && <CaseOverview key={path} ctx={ctx} detail={detail} />}
        {(overview || tab === tabs[1]) && (
          <CaseData overview={overview} count={members.length}>
            <div className={'grid min-w-0 gap-4 ' + (overview ? 'xl:grid-cols-[2fr_1fr]' : '')}>
              <Section title="案件基本信息" action={<Badge>{m.permission}</Badge>}>
                <dl className="grid min-w-0 gap-4 border-t border-line pt-4 sm:grid-cols-2 lg:grid-cols-3">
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
                        <span className="flex min-w-0 items-center gap-3 break-words">
                          <span
                            aria-hidden="true"
                            className="grid size-8 shrink-0 place-items-center rounded-full bg-[#e9eafb] font-semibold text-teal"
                          >
                            {Array.from(p.display_name)[0]}
                          </span>
                          <span className="min-w-0">{p.display_name}</span>
                        </span>
                        <Badge tone={p.role === 'lead' ? 'green' : 'neutral'}>
                          {roleNames[p.role]}
                        </Badge>
                      </li>
                    ))}
                  </ul>
                </Section>
              )}
            </div>
          </CaseData>
        )}
        {tab === tabs[1] && edit && ctx.options.cause_catalog && (
          <RulePanel item={m} catalog={ctx.options.cause_catalog} />
        )}
        {overview && m.actions.includes('manage') && <CaseTasks ctx={ctx} path={path} />}
        {tab === tabs[1] && m.actions.includes('manage') && (
          <SemanticPolicy key={path} ctx={ctx} path={path} />
        )}
        {tab === tabs[2] && <Team detail={detail} ctx={ctx} />}
        {tab === tabs[4] &&
          (ctx.options.evidence_intake ? (
            <Intake ctx={ctx} item={m} />
          ) : (
            <Section title="当前服务为 V0.2">
              <p>
                证据收件需要启动 V0.3。请保存操作并退出登录，再依次双击「停止案轴」和「启动案轴」。
              </p>
            </Section>
          ))}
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
                {history.items.slice(0, overview ? 2 : undefined).map((event) => (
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
      {deleting && <RecycleCase ctx={ctx} item={m} close={() => setDeleting(false)} />}
    </>
  )
}

function CaseData({
  overview,
  count,
  children,
}: {
  overview: boolean
  count: number
  children: React.ReactNode
}) {
  return overview ? (
    <details>
      <summary className="text-teal py-2 cursor-pointer">案件基本信息与团队 · {count} 人</summary>
      {children}
    </details>
  ) : (
    <>{children}</>
  )
}
