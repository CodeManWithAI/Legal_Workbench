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
type Job = { action: keyof typeof labels; member?: Member; grant?: Grant }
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
      sub="上传权限仅用于本案。文件接入尚未开放。"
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
          const current = rows.find((g) => ['active', 'paused'].includes(g.state))
          const g = current ?? rows[0]
          const lead = m.role === 'lead'
          const mine = m.member_id === ctx.user.membership_id
          const visible = manage || mine || lead
          const buttons = (action: Job['action']) => (
            <button
              type="button"
              onClick={() => setJob({ action, member: m, grant: current })}
              className={
                'min-h-10 font-medium ' +
                (action === 'remove' || action === 'revoke' ? 'text-rust' : 'text-teal')
              }
            >
              {labels[action]}
            </button>
          )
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
                <div className="min-w-36 flex-1">
                  <Badge
                    tone={
                      lead || current?.state === 'active' ? 'green' : current ? 'amber' : 'neutral'
                    }
                  >
                    上传 · {lead ? '默认允许' : g ? states[g.state] : '未授权'}
                  </Badge>
                  {current && (
                    <p className="mt-1 text-xs text-muted">截至 {showDate(current.valid_until)}</p>
                  )}
                  {manage && current?.state === 'paused' && !current.can_confirm && (
                    <p className="mt-1 text-xs text-muted">此前交接已暂停，需先撤销再授权</p>
                  )}
                </div>
              )}
              {manage && !lead && (
                <div className="flex flex-wrap gap-x-4 lg:justify-end">
                  {current?.can_confirm && buttons('confirm')}
                  {buttons(current ? 'revoke' : 'grant')}
                  {buttons('remove')}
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
  const label = labels[action]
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
            payload = { grantee_id: member!.id, action: 'upload', scope: 'case', valid_until }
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
          交接后你将完全退出本案，失去本案访问权限。现有上传授权暂停，由接任律师逐项确认。
        </Notice>
      )}
      {action === 'remove' && (
        <Notice tone="red">
          移除后该成员将无法访问本案。{grant ? '其上传授权也将一并撤销。' : ''}
        </Notice>
      )}
      {action === 'revoke' && <Notice>本次只撤销上传权限，该成员仍然可以查看本案基本信息。</Notice>}
      {granting && (
        <>
          <Notice>
            范围为本案，仅授予上传资格，不包含阅卷、审核和导出。
            {action === 'confirm' ? '确认后将另发授权，有效期不能超过原截止时间。' : ''}
          </Notice>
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
