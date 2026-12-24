import { CauseField } from './CauseRules'
import { useRef, useState, type FormEvent, type ReactNode } from 'react'
import { Button, Notice } from './ui'
import { Field, Modal } from './Controls'
import { Failure, type Matter } from './api'
import { type Context, type Write, submit } from './case-api'

type FormProps = {
  ctx: Context
  title: string
  label: string
  close: () => void
  children: ReactNode
  prepare: (form: FormData) => Write
  complete: (id: string, form: FormData) => void
  sensitive?: boolean
  danger?: boolean
}

export function CaseForm({
  ctx,
  title,
  label,
  children,
  prepare,
  complete,
  close,
  sensitive,
  danger,
}: FormProps) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const lock = useRef(false)
  const intent = useRef({ signature: '', key: '' })
  async function send(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    if (lock.current) return
    lock.current = true
    setBusy(true)
    setError('')
    const form = new FormData(e.currentTarget)
    const pass = e.currentTarget.querySelector<HTMLInputElement>('input[type=password]')
    const password = pass?.value ?? ''
    if (pass) pass.value = ''
    let change: Write | undefined
    try {
      change = prepare(form)
      const signature = JSON.stringify(change)
      if (intent.current.signature !== signature)
        intent.current = { signature, key: crypto.randomUUID() }
      const result = await submit(ctx, change, intent.current.key, password)
      if (!ctx.signal.aborted) complete(result.id, form)
    } catch (ex) {
      if (ctx.signal.aborted) return
      const err = ex as Failure
      if (change?.review?.action === 'handover' && [404, 503].includes(err.status)) {
        ctx.open(
          location.pathname,
          undefined,
          '未收到交接回执，已重新核对案件权限。若当前已无访问权限，请由接任人核对操作记录。',
        )
      } else if (
        [401, 404, 412, 409].includes(err.status) ||
        (err.status === 403 && err.code !== 'PASSWORD_INVALID')
      ) {
        ctx.open(location.pathname, undefined, err.message)
      } else if (err.status === 503) {
        setError('暂时无法确认操作结果。请取消并刷新核对，或使用原内容重试。')
      } else {
        setError(err.message)
        pass?.focus()
      }
    } finally {
      lock.current = false
      setBusy(false)
    }
  }
  const cancel = () => {
    if (!lock.current) close()
  }
  return (
    <Modal title={title} close={cancel}>
      <form onSubmit={send} className="grid gap-5">
        {children}
        {sensitive && (
          <Field label="本人登录密码">
            <input
              className="field"
              type="password"
              required
              autoComplete="current-password"
              placeholder="仅确认本次操作"
              maxLength={512}
            />
          </Field>
        )}
        {error && (
          <div role="alert">
            <Notice tone="red">{error}</Notice>
          </div>
        )}
        <div className="flex justify-end gap-3 border-t border-line pt-5">
          <Button disabled={busy} onClick={cancel}>
            取消
          </Button>
          <Button tone={sensitive || danger ? 'danger' : 'primary'} type="submit" disabled={busy}>
            {busy ? '正在提交…' : label}
          </Button>
        </div>
      </form>
    </Modal>
  )
}

export function RecycleCase({
  ctx, item, close, restore = false,
}: {
  ctx: Context
  item: Matter
  close: () => void
  restore?: boolean
}) {
  const path = '/cases/' + item.id
  return (
    <CaseForm
      ctx={ctx}
      title={restore ? '恢复案件？' : '将案件移入回收站？'}
      label={restore ? '确认恢复' : '移入回收站'}
      danger={!restore}
      close={close}
      prepare={() => ({
        path: path + (restore ? '/restore' : '/trash'),
        revision: item.revision,
        payload: { case_no: item.case_no },
      })}
      complete={() => ctx.open(restore ? path : '/cases', undefined,
        restore ? '案件已恢复。' : '案件已移入回收站，可在「我的案件」中恢复。')}
    >
      <div className="rounded-lg bg-canvas p-4 break-words">
        <p className="font-bold">{item.title}</p>
        <p className="mt-1 text-sm text-muted">{item.case_no}</p>
      </div>
      <p className="leading-7">
        {restore
          ? '恢复后，团队成员可按当前有效权限重新访问本案。'
          : '移入后，所有成员将无法打开本案。原件和操作历史会保留，主办律师可在回收站恢复案件。'}
      </p>
    </CaseForm>
  )
}

export function CaseEditor({
  ctx,
  item,
  close,
}: {
  ctx: Context
  item?: Matter
  close: () => void
}) {
  const opts = ctx.options
  const types = Array.from(new Set([...(item ? [item.case_type] : []), ...opts.case_types]))
  const [kind, setKind] = useState(item?.case_type ?? types[0])
  const [choice, setChoice] = useState(item?.cause ?? '')
  const [owner, setOwner] = useState(item?.lead_id ?? ctx.user.membership_id)
  return (
    <CaseForm
      ctx={ctx}
      close={close}
      title={item ? '编辑案件信息' : '新建案件'}
      label={item ? '保存修改' : '正式建案'}
      prepare={(form) => {
        const {confirm_code, ...values} = Object.fromEntries(form)
        if (!String(values.title).trim()) throw new Error('请填写案件名称。')
        return {
          path: item ? '/cases/' + item.id : '/cases',
          method: item ? 'PATCH' : 'POST',
          revision: item?.revision,
          payload: confirm_code ? {
            ...values, confirm_cause: {code: confirm_code, stamp: opts.cause_catalog?.stamp}
          } : values,
        }
      }}
      complete={(id) => {
        if (item) ctx.open('/cases/' + item.id + '?tab=案件信息', undefined, '案件信息已保存。')
        else if (owner === ctx.user.membership_id)
          ctx.open('/cases/' + id, undefined, '案件已创建。')
        else ctx.open('/cases', undefined, '案件已创建。你未加入办案团队，无法查看该案件。')
      }}
    >
      <Field label="案件名称 *">
        <input
          name="title"
          className="field"
          required
          autoFocus
          defaultValue={item?.title}
          placeholder="输入便于团队识别的案件名称"
          maxLength={200}
        />
      </Field>
      <div className="grid items-start gap-4 sm:grid-cols-2">
        <Field label="案件类型 *">
          <select name="case_type" className="field" required value={kind}
            onChange={e => {setKind(e.target.value); setChoice('')}}>
            {types.map((t) => (
              <option key={t}>{t}</option>
            ))}
          </select>
        </Field>
        <Field label="诉讼阶段 *">
          <select name="stage" className="field" required defaultValue={item?.stage}>
            {opts.stages.map((t) => (
              <option key={t}>{t}</option>
            ))}
          </select>
        </Field>
        <Field label="主办律师 *">
          {item ? (
            <input
              className="field bg-paper"
              value={item.lead_name}
              readOnly
              title="在团队与权限中交接主办"
            />
          ) : (
            <select
              className="field"
              name="lead_id"
              required
              value={owner}
              onChange={(e) => setOwner(e.target.value)}
            >
              {opts.leads.map((p) => (
                <option key={p.member_id} value={p.member_id}>
                  {p.display_name}
                </option>
              ))}
            </select>
          )}
        </Field>
        <Field label="代理方">
          <input
            className="field"
            name="represented_party"
            defaultValue={item?.represented_party ?? ''}
            placeholder="待确认"
            maxLength={200}
          />
        </Field>
      </div>
      {!item && owner !== ctx.user.membership_id && (
        <Notice>建案后仅指定主办能查看此案，你将返回案件列表。</Notice>
      )}
      <CauseField ctx={ctx} item={item} kind={kind} owner={owner} choice={choice} setChoice={setChoice} />
      <Field label="客户目标">
        <textarea
          className="field"
          rows={2}
          maxLength={2000}
          name="goal"
          defaultValue={item?.goal ?? ''}
          placeholder="记录客户的诉求或约束，可后补"
        />
      </Field>
    </CaseForm>
  )
}
