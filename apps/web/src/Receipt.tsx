import { api } from './api'
import { showDate, type Context } from './case-api'
import { write, sha, type Item } from './intake-api'
import { Button, Notice } from './ui'
import { Field } from './Controls'

type Props = {
  ctx: Context
  i: Item
  url: string
  busy: boolean
  manager: boolean
  correct?: () => void
  act: (fn: () => Promise<unknown>) => void
  refresh: () => Promise<void>
}
const decisions: Record<string, string> = {
  CHECKED: '收件已核对，待解析',
  RETURN: '已退回，待补正',
  PENDING: '待核',
}

export function Receipt({ i, ctx, url, busy, manager, correct, act, refresh }: Props) {
  const ready = i.state === 'ACCEPTED'
  async function original() {
    const blob = await api<Blob>(url + '/original?file_version_id=' + i.file_version_id, {
      signal: ctx.signal,
      binary: true,
      active: true,
    })
    if ((await sha(blob)) !== i.sha256) throw Error('原件摘要不符，已停止读取。')
    if (ctx.signal.aborted) return
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = i.original_name
    a.click()
    setTimeout(() => URL.revokeObjectURL(a.href), 0)
  }
  const save = (path: string, form: HTMLFormElement) =>
    act(async () => {
      const body = Object.fromEntries(new FormData(form).entries())
      await write(
        ctx,
        url + '/' + path,
        body,
        i.revision,
        crypto.randomUUID(),
        path === 'organization' ? 'PATCH' : 'POST',
      )
      await refresh()
    })
  return (
    <>
      {manager && (
        <div className="rounded-xl bg-paper p-3 grid gap-2 text-sm break-all">
          <p>
            提供方{' '}
            {i.provider_name || i.provider_org
              ? [i.provider_name, i.provider_org].filter(Boolean).join(' · ')
              : '来源不明 · ' + i.unknown_reason}
            　{[i.source_type, i.delivery_channel, i.copy_kind].join(' · ')}
          </p>
          <p>
            接收人 {i.receiver_name}　{showDate(i.received_at)}
          </p>
          <p className="text-xs text-muted">条目 ID {i.id}</p>
          {i.duplicate_of_id && <p>同案存在相同文件，本次独立核对。</p>}
          {i.prior_item_id && (
            <p>
              补正自 {i.prior_item_id} · {i.change_reason}
            </p>
          )}
          {i.source_check && <strong className="text-teal">{decisions[i.source_check]}</strong>}
          {i.reviews?.map((r, j) => (
            <p key={j}>
              {showDate(r.created_at)}　{decisions[r.decision]} · {r.reason}
            </p>
          ))}
        </div>
      )}
      {ready && i.read_original && (
        <div className="grid min-w-0 gap-2 justify-items-start">
          <p className="break-all font-mono text-xs text-muted">SHA-256　{i.sha256}</p>
          {ctx.options.evidence_organization && (
            <Button
              disabled={busy}
              onClick={() =>
                ctx.open(
                  url.split('/submissions/')[0] +
                    '?tab=证据材料库&item=' +
                    i.id +
                    '&batch=' +
                    url.split('/submissions/')[1].split('/')[0],
                )
              }
            >
              定位到材料库
            </Button>
          )}
          <Button disabled={busy} onClick={() => act(original)}>
            下载只读原件
          </Button>
        </div>
      )}
      {ready && manager && (
        <details>
          <summary className="font-semibold text-teal">核对来源</summary>
          <form
            className="grid gap-3 mt-3"
            onSubmit={(e) => {
              e.preventDefault()
              save('source-check', e.currentTarget)
            }}
          >
            <input name="file_version_id" type="hidden" value={i.file_version_id} />
            <Field label="核对决定">
              <select name="decision" className="field" defaultValue="PENDING">
                <option value="PENDING">待核</option>
                <option value="CHECKED" disabled={!!i.unknown_reason}>
                  已核对
                </option>
                <option value="RETURN">退回补正</option>
              </select>
            </Field>
            {i.unknown_reason && <Notice>来源不明，需补正后再核对。</Notice>}
            <Field label="核对意见">
              <input name="reason" maxLength={500} required className="field" />
            </Field>
            <Button type="submit" disabled={busy}>
              保存核对
            </Button>
          </form>
        </details>
      )}
      {i.organize && i.category && (
        <p className="break-all">
          分类 · {i.category}　{i.notes}
        </p>
      )}
      {ready && i.organize && (
        <details>
          <summary className="font-semibold text-teal">整理材料</summary>
          <form
            className="grid gap-3 mt-3"
            onSubmit={(e) => {
              e.preventDefault()
              save('organization', e.currentTarget)
            }}
          >
            <Field label="分类">
              <input
                name="category"
                maxLength={60}
                className="field"
                defaultValue={i.category || ''}
                required
              />
            </Field>
            <Field label="整理备注">
              <input name="notes" maxLength={500} className="field" defaultValue={i.notes || ''} />
            </Field>
            <Button type="submit" disabled={busy}>
              保存整理
            </Button>
          </form>
        </details>
      )}
      {correct && i.state !== 'BLOCKED' && (
        <div>
          <Button disabled={busy} onClick={correct}>
            补交更正
          </Button>
        </div>
      )}
      {i.report && i.receipt_no && i.state !== 'BLOCKED' && (
        <details>
          <summary className="text-rust">报告误传</summary>
          <form
            className="grid gap-3 mt-3"
            onSubmit={(e) => {
              e.preventDefault()
              save('report-misfile', e.currentTarget)
            }}
          >
            <Notice tone="red">
              报告后立即封锁原件，并通知本案主办核查。请在正确案件另建收件。
            </Notice>
            <Field label="误传原因">
              <input name="reason" className="field" required maxLength={300} />
            </Field>
            <Button type="submit" tone="danger" disabled={busy}>
              确认封锁
            </Button>
          </form>
        </details>
      )}
    </>
  )
}
