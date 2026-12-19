import { useState } from 'react'
import { Button, Badge, Notice, Section } from './ui'
import { Field } from './Controls'
import { CaseForm } from './CaseForm'
import {
  localDate,
  roleNames,
  showDate,
  type Context,
  type Details,
  type Grant,
  type Member,
} from './case-api'

const labels = {
  add: '添加成员',
  grant: '授予上传权',
  revoke: '撤销上传权',
  remove: '移除成员',
  handover: '主办交接',
  confirm: '确认授权',
}
export const permissions: Record<string, string> = {
  upload: '上传',
  read_original: '原件查看',
  organize: '整理',
  edit_split: '草稿编辑',
  verify_material: '材料核验',
  confirm_split: '拆分确认',
  verify_fact: '事实核验',
  confirm_origin: '来源分组确认',
  resolve_conflict: '冲突处置',
}
const scopeNames: Record<string, string> = { case: '本案', task: '指定任务', item: '指定条目' }
type Job = { permission?: string; action: keyof typeof labels; member?: Member; grant?: Grant }
type Props = { ctx: Context; detail: Details }
const states: Record<string, string> = {
  active: '已授权',
  paused: '已暂停',
  expired: '已到期',
  confirmed: '已另发',
  revoked: '已撤销',
}

export function Team({ ctx, detail }: Props) {
  const { item, members, candidates, grants, successors } = detail
  const manage = item.actions.includes('manage')
  const [job, setJob] = useState<Job>()
  return (
    <Section
      title="办案团队"
      sub="各项权限单独授予，复核密码后生效。"
      action={
        manage && (
          <div className="flex gap-2">
            <Button disabled={!successors.length} onClick={() => setJob({ action: 'handover' })}>
              主办交接
            </Button>
            <Button
              disabled={!candidates.length}
              tone="primary"
              onClick={() => setJob({ action: 'add' })}
            >
              添加成员
            </Button>
          </div>
        )
      }
    >
      <ul className="divide-y divide-line border-t border-line">
        {members.map((m) => {
          const rows = grants.filter((g) => g.grantee_id === m.id)
          const lead = m.role === 'lead'
          const mine = m.member_id === ctx.user.membership_id
          const visible = manage || mine || lead
          const current = rows.filter((g) => ['active', 'paused'].includes(g.state))
          return (
            <li
              key={m.id}
              className="flex flex-wrap items-center gap-4 py-5 lg:grid lg:grid-cols-[1fr_1fr_17rem]"
            >
              <div className="flex min-w-40 flex-1 items-center gap-3">
                <span
                  aria-hidden
                  className="grid size-10 shrink-0 place-items-center rounded-full bg-canvas font-bold text-teal"
                >
                  {m.display_name[0]}
                </span>
                <div>
                  <div className="font-bold">
                    {m.display_name}
                    {mine ? '（我）' : ''}
                  </div>
                  <div className="mt-1 text-xs text-muted">{roleNames[m.role]}</div>
                </div>
              </div>
              {visible && (
                <div className="flex-1 min-w-0 lg:col-span-2 grid gap-2">
                  {Object.entries(permissions)
                    .filter(
                      ([key]) =>
                        key === 'upload' ||
                        (ctx.options.evidence_intake &&
                          (['organize', 'read_original'].includes(key) ||
                            (ctx.options.evidence_organization &&
                              (key === 'edit_split' || m.role !== 'assistant')))),
                    )
                    .map(([key, text]) => {
                      const g = current.find((g) => g.action === key)
                      const last = g ?? rows.find((g) => g.action === key)
                      return (
                        <div className="flex gap-2 items-center flex-wrap" key={key}>
                          <Badge
                            tone={lead || g?.state === 'active' ? 'green' : g ? 'amber' : 'neutral'}
                          >
                            {text} · {lead ? '默认允许' : last ? states[last.state] : '未授权'}
                          </Badge>
                          {g && (
                            <span className="text-xs text-muted">
                              {scopeNames[g.scope]} · {g.levels?.join(' / ')}
                              {g.ids?.length > 0 && ' · ' + g.ids.length + ' 项'} · 至{' '}
                              {showDate(g.valid_until)}
                            </span>
                          )}
                          {manage && !lead && (
                            <div className="ml-auto flex flex-wrap gap-3">
                              {g?.can_confirm && (
                                <button
                                  className="text-teal"
                                  onClick={() =>
                                    setJob({
                                      action: 'confirm',
                                      member: m,
                                      grant: g,
                                      permission: key,
                                    })
                                  }
                                >
                                  {key === 'upload' ? '确认授权' : '确认' + text + '权'}
                                </button>
                              )}
                              <button
                                className={g ? 'text-rust' : 'text-teal'}
                                onClick={() =>
                                  setJob({
                                    action: g ? 'revoke' : 'grant',
                                    member: m,
                                    grant: g,
                                    permission: key,
                                  })
                                }
                              >
                                {g ? '撤销' : '授予'}
                                {text}权
                              </button>
                            </div>
                          )}
                        </div>
                      )
                    })}
                  {manage && !lead && (
                    <button
                      className="justify-self-end text-rust"
                      onClick={() => setJob({ action: 'remove', member: m, grant: current[0] })}
                    >
                      移除成员
                    </button>
                  )}
                </div>
              )}
            </li>
          )
        })}
      </ul>
      {job && <TeamDialog job={job} ctx={ctx} detail={detail} close={() => setJob(undefined)} />}
    </Section>
  )
}

function TeamDialog({ ctx, detail, job, close }: Props & { job: Job; close: () => void }) {
  const { item, candidates, successors } = detail
  const base = '/cases/' + item.id
  const { action, member, grant } = job
  const handover = action === 'handover'
  const adding = action === 'add'
  const sensitive = !(adding || (action === 'remove' && !grant))
  const granting = action === 'grant' || action === 'confirm'
  const people = handover ? successors : candidates
  const end = localDate(
    action === 'confirm' ? Date.parse(grant!.valid_until) : Date.now() + 30 * 86400000,
  )
  const permission = job.permission ?? 'upload'
  const [scope, setScope] = useState('case')
  const label = labels[action].replace('上传', permissions[permission])
  return (
    <CaseForm
      ctx={ctx}
      close={close}
      title={label}
      label={handover ? '确认交接' : adding ? '确认添加' : label}
      sensitive={sensitive}
      complete={() =>
        ctx.open(
          handover ? '/cases' : base + '?tab=团队与权限',
          undefined,
          handover ? '交接已完成，你已退出该案件。' : label + '成功。',
        )
      }
      prepare={(form) => {
        const reason = String(form.get('reason') ?? '').trim()
        const person = String(form.get('person') ?? '')
        const valid_until = granting ? new Date(String(form.get('until'))).toISOString() : ''
        let target_id = item.id,
          revision = item.revision
        let path: string, payload: object
        switch (action) {
          case 'add':
            path = base + '/members'
            payload = {
              member_id: person,
              role: candidates.find((p) => p.member_id === person)!.roles[0],
            }
            break
          case 'handover':
            path = base + '/handover'
            payload = { new_lead_id: person, reason }
            break
          case 'remove':
            target_id = member!.id
            path = base + '/members/' + target_id + '/remove'
            payload = { reason }
            break
          case 'grant':
            path = base + '/grants'
            payload = {
              grantee_id: member!.id,
              action: permission,
              scope: !ctx.options.evidence_intake
                ? 'case'
                : {
                    kind: scope,
                    levels: form.getAll('levels'),
                    ids:
                      scope === 'case'
                        ? []
                        : String(form.get('ids'))
                            .trim()
                            .split(/[,，\s]+/),
                  },
              valid_until,
            }
            break
          default:
            target_id = grant!.id
            path = base + '/grants/' + target_id + '/' + action
            payload = action === 'confirm' ? { valid_until } : { reason }
            revision = grant!.revision
        }
        return {
          path,
          payload,
          revision,
          review: sensitive ? { case_id: item.id, target_id, action } : undefined,
        }
      }}
    >
      <div className="rounded-xl bg-paper p-4 leading-6">
        <p className="font-semibold break-words">{item.title}</p>
        <p className="text-muted">
          {item.case_no}
          {member ? ' · ' + member.display_name + ' · ' + roleNames[member.role] : ''}
        </p>
      </div>
      {(adding || handover) && (
        <Field label={adding ? '选择成员' : '接任律师'}>
          <select required name="person" className="field" defaultValue="">
            <option disabled value="">
              请选择
            </option>
            {people.map((p) => (
              <option key={p.member_id} value={p.member_id}>
                {p.display_name} · {roleNames[p.roles[0]]}
              </option>
            ))}
          </select>
        </Field>
      )}
      {adding && <Notice>入组后可以查阅案件基本信息。上传权限需要单独授予。</Notice>}
      {handover && (
        <Notice tone="red">
          交接后你将完全退出本案，失去本案访问权限。现有授权暂停，由接任律师逐项确认。
        </Notice>
      )}
      {action === 'remove' && (
        <Notice tone="red">
          移除后该成员将无法访问本案。{grant ? '其授权也将一并撤销。' : ''}
        </Notice>
      )}
      {action === 'revoke' && (
        <Notice>本次只撤销{permissions[permission]}权，该成员仍然可以查看本案基本信息。</Notice>
      )}
      {granting && (
        <>
          <Notice>
            本次仅授予{permissions[permission]}权。
            {grant && scopeNames[grant.scope] + ' · ' + (grant.levels ?? []).join(' / ')}
            {action === 'confirm' ? '确认后将另发授权，有效期不能超过原截止时间。' : ''}
          </Notice>
          {ctx.options.evidence_intake && action === 'grant' && (
            <>
              <Field label="授权范围">
                <select className="field" value={scope} onChange={(e) => setScope(e.target.value)}>
                  {Object.entries(scopeNames).map(([k, v]) => (
                    <option value={k} key={k}>
                      {v}
                    </option>
                  ))}
                </select>
              </Field>
              {scope !== 'case' && (
                <Field label={scopeNames[scope] + ' ID（从收件页复制，可用逗号分隔）'}>
                  <input name="ids" className="field" required />
                </Field>
              )}
              <fieldset className="flex gap-5">
                <legend className="mb-2">允许的敏感等级</legend>
                {['L1', 'L2', 'L3'].map((k) => (
                  <label key={k}>
                    <input type="checkbox" name="levels" defaultChecked={k !== 'L3'} value={k} />{' '}
                    {k}
                  </label>
                ))}
              </fieldset>
            </>
          )}
          <Field label="授权截止时间">
            <input
              type="datetime-local"
              name="until"
              className="field"
              required
              defaultValue={end}
              max={action === 'confirm' ? end : undefined}
              min={localDate(Date.now())}
            />
          </Field>
        </>
      )}
      {!granting && !adding && (
        <Field label="操作原因">
          <input
            className="field"
            name="reason"
            maxLength={300}
            required
            placeholder="填写简要原因，请勿包含卷宗正文"
          />
        </Field>
      )}
    </CaseForm>
  )
}
