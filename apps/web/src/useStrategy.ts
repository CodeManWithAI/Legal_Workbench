import { useCallback, useEffect, useRef, useState } from 'react'
import { api, Failure } from './api'
import { write } from './intake-api'
import type { EvidenceProps } from './EvidenceSources'

export const labels = {
  name: '方案名称', premise: '法律与事实前提', risks: '未决风险', steps: '行动顺序', owner: '责任人',
  time: '预计用时', cost: '预计费用', estimate: '估算依据', switch: '转向条件', fallback: '最不利情形下的准备', missing: '阻断选择的关键缺口',
}
export const clientLabels = { name: '委托人', goal: '委托目标', limits: '期限与硬约束', preference: '偏好' }
export type Client = Record<keyof typeof clientLabels, string> & { confirmed: boolean }
export type Path = Record<keyof typeof labels, string> & { key: string; support: string[]; counter: string[]; conflicts: string[] }
export type Draft = { clients: Client[]; paths: Path[] }
export type Checks = Record<string, { time: string; cost: string; blocked: string[]; counter_missing: boolean }>
type Limits = { scope: string; risks: string[]; effect: string; uncovered: string[] }
type Version = { id: string; number: number; current: boolean; draft: Draft; aliases: Record<string,string>
  affected: string[]; limits: Limits; checks: Checks }
type Event = { action: string; number: number; path: string | null; item: string | null; reason: string; at: string; actor: string }
export type Strategy = Limits & { basis: string; revision: number; items: { id: string; name: string; receipt: string; new: boolean }[]
  versions: Version[]; events: Event[] }

export const client = (): Client => ({ name: '', goal: '', limits: '', preference: '', confirmed: false })
export const path = (name: string): Path => ({
  key: crypto.randomUUID(), name, premise: '', risks: '', steps: '', owner: '', time: '', cost: '', estimate: '',
  switch: '', fallback: '', missing: '', support: [], counter: [], conflicts: [],
})
export function editable(v?: Version): Draft {
  if (!v) return { clients: [client()], paths: [path('主方案')] }
  const current = (a: string) => v.aliases[a] ? [v.aliases[a]] : []
  return { clients: v.draft.clients, paths: v.draft.paths.map(p => ({
    ...p, support: p.support.flatMap(current), counter: p.counter.flatMap(current),
  })) }
}

export function useStrategy({ base, ctx, lost }: EvidenceProps, run: string) {
  const url = base + '/organization/arguments/runs/' + run + '/strategy'
  const [data, setData] = useState<Strategy>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [keys] = useState(() => new Map<string, string>())
  const active = useRef<AbortController | null>(null)
  const denied = useRef(lost)
  denied.current = lost
  const request = useCallback(async (suffix = '', body?: object, done?: (checks?: Checks) => void) => {
    if (active.current) return
    const controller = new AbortController()
    active.current = controller
    const signal = AbortSignal.any([controller.signal, ctx.signal])
    setBusy(true)
    setError('')
    try {
      if (body && data) {
        const packet = { ...body, basis: data.basis }
        const signature = JSON.stringify([suffix, packet, data.revision])
        const key = keys.get(signature) ?? crypto.randomUUID()
        keys.set(signature, key)
        const res = await write<{ checks?: Checks }>({ ...ctx, signal }, url + suffix, packet, data.revision, key)
        if (signal.aborted) return
        if (suffix === '/preview') {
          keys.delete(signature)
          done?.(res.checks)
          return
        }
      }
      const latest = await api<Strategy>(url, { signal })
      if (!signal.aborted) {
        keys.clear()
        setData(latest)
        done?.()
      }
    } catch (e) {
      if (signal.aborted) return
      if (e instanceof Failure && [401, 403, 404].includes(e.status)) {
        setData(undefined)
        return denied.current()
      }
      if (e instanceof Failure && e.status === 412) {
        setData(undefined)
        setError('论证或策略版本已变化，请重新载入最新决定。')
      } else {
        setError(e instanceof Failure && e.status < 500 ? e.message : '暂未收到回执。请恢复连接后重试，原请求编号会保留。')
      }
    } finally {
      if (active.current === controller) active.current = null
      if (!signal.aborted) setBusy(false)
    }
  }, [ctx, data, keys, url])
  const latest = useRef(request)
  latest.current = request
  useEffect(() => {
    void latest.current()
    return () => {
      active.current?.abort()
      active.current = null
    }
  }, [url])
  return { data, busy, error, request }
}
