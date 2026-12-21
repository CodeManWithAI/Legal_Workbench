import { useEffect, useState } from 'react'
import { api, Failure } from './api'
import type { Context } from './case-api'
import { Button, Notice, Section } from './ui'

export type Policy = {
  enabled: boolean
  available: boolean
  revision: number
  case_limit: string
  item_limit: string
  settled: string
  reserved: string
  pending: string
  warning: number
}

export function BudgetWarning({ level }: { level: number }) {
  if (level < 50) return null
  const color = level >= 90 ? 'bg-red-50 text-red-800' : level >= 80 ? 'bg-yellow-100 text-yellow-900' : 'bg-paper text-teal'
  return (
    <p className={'rounded-lg p-2 ' + color} role="status">
      本案额度占用已达 {level}%{level >= 100 ? '，已停止新增调用' : '，余额不足以预留下一笔时会提前暂停'}。
    </p>
  )
}

export function SemanticPolicy({ ctx, path }: { ctx: Context; path: string }) {
  const endpoint = path + '/semantic-policy'
  const [policy, setPolicy] = useState<Policy>()
  const [error, setError] = useState('')
  const [saved, setSaved] = useState(false)
  const [busy, setBusy] = useState(false)
  const [reload, setReload] = useState(0)
  const { signal, open } = ctx

  function failed(e: unknown) {
    if (signal.aborted) return
    if (e instanceof Failure && [401, 403].includes(e.status)) return open('/cases')
    setPolicy(undefined)
    setError(e instanceof Failure && e.status === 412
      ? '设置已变更，请重新读取后核对。'
      : '暂时无法核实当前设置，请重新读取。可继续本地复核。')
  }

  useEffect(() => {
    const controller = new AbortController()
    const request = AbortSignal.any([signal, controller.signal])
    api<Policy>(endpoint, { signal: request })
      .then(value => { if (!request.aborted) setPolicy(value) })
      .catch(e => { if (!request.aborted) failed(e) })
    return () => controller.abort()
  }, [signal, endpoint, reload])

  async function save(form: HTMLFormElement) {
    if (!policy || busy) return
    const data = new FormData(form)
    const enabled = data.has('enabled')
    if (enabled && !policy.available) return
    setBusy(true)
    setSaved(false)
    try {
      const result = await api<Policy>(endpoint, {
        signal, method: 'PUT', token: ctx.user.csrf_token, revision: policy.revision,
        key: crypto.randomUUID(),
        body: { enabled, case_limit: data.get('case_limit'), item_limit: data.get('item_limit') },
      })
      if (!signal.aborted) {
        setPolicy(result)
        setSaved(true)
      }
    } catch (e) {
      failed(e)
    } finally {
      if (!signal.aborted) setBusy(false)
    }
  }

  return (
    <Section title="本案语义辅助" sub="DeepSeek Flash · 材料解析仍在本机完成">
      {error ? (
        <Notice>{error} <Button onClick={() => { setError(''); setReload(n => n + 1) }}>重新读取</Button></Notice>
      ) : !policy ? (
        <p role="status">正在核对授权与用量…</p>
      ) : (
        <form key={policy.revision} className="grid gap-4" onChange={() => setSaved(false)}
          onSubmit={event => { event.preventDefault(); void save(event.currentTarget) }}>
          <p>当前授权{policy.enabled ? '已开启' : '已关闭'}。开启后，新材料完成本地解析时，仅允许符合外发条件的 L1 文本经最小化脱敏后自动发送，可能产生费用。旧件不补跑，关闭后停止新发送。</p>
          {!policy.available && <Notice>自动分析服务未就绪，暂不能开启。可继续本地整理。</Notice>}
          <fieldset disabled={busy} className="grid gap-4 min-w-0">
            <label className="flex gap-2 items-center">
              <input type="checkbox" name="enabled" defaultChecked={policy.enabled && policy.available}
                disabled={!policy.available} />
              允许本案新材料自动发送至 DeepSeek Flash
            </label>
            {!policy.available && policy.enabled && <Notice>已有授权仍处于开启状态，保存将同时关闭授权。</Notice>}
            <div className="flex gap-4 flex-wrap">
              {(['case_limit', 'item_limit'] as const).map(name => (
                <label key={name} className="grid gap-1">
                  {name === 'case_limit' ? '每案上限（元）' : '每件上限（元）'}
                  <input className="border border-line rounded-lg p-2 w-40" required type="number"
                    name={name} min="0.01" step="0.01" defaultValue={policy[name]} />
                </label>
              ))}
            </div>
          </fieldset>
          <p className="text-sm text-muted">默认每案 10 元、每件 1 元。调整限额不会增加律所或案件账户的可用余额。达到 50%、80%、90%、100% 时提示，预留金额也占用额度。</p>
          <p className="tabular-nums">本案已结算 ¥{policy.settled} · 预留 ¥{policy.reserved}（含待核对 ¥{policy.pending}）</p>
          <BudgetWarning level={policy.warning} />
          <div className="flex items-center gap-3 flex-wrap">
            <Button type="submit" tone="primary" disabled={busy}>{busy ? '保存中…' : '保存语义设置'}</Button>
            {saved && <span role="status">已保存本案设置</span>}
          </div>
        </form>
      )}
    </Section>
  )
}
