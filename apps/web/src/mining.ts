import { useEffect, useRef, useState } from 'react'
import { api, Failure } from './api'
import { write } from './intake-api'
import type { EvidenceProps, Source } from './EvidenceSources'

export const skills: Record<string, string> = {
  C03: '有利证据', C04: '不利证据', C05: '矛盾分析',
  C06: '证据关联', C10: '证据缺口', C11: '关键线索',
}
export type Plan = {
  version: string; sources: Source[]; eligible: number; omitted: number
  model_available: boolean; limit: number
}
export type Citation = { id: string; quote: string }
export type Finding = {
  text: string
  refs: Citation[]
  proposition?: string | null
  review: { decision: string; reason: string; at: string } | null
}
export type Branch = {
  id: string; phase: 'INITIAL' | 'SPECIAL'; skill: string
  status: 'QUEUED' | 'RUNNING' | 'FOUND' | 'NO_HIT' | 'UNCOVERED' | 'PARTIAL' | 'CANCELLED'
  engine: string; reason: string; findings: Finding[]; covered: string[]; uncovered: string[]
  started_at: string | null; finished_at: string | null; attempts: number
}
export type Run = {
  id: string; revision: number; created_at: string
  fact_link?: boolean
  state: 'RUNNING' | 'WAITING' | 'REVIEW' | 'CANCELLED' | 'STALE'
  question: string; mode: 'rules' | 'bge'
  batch_id: string | null; decision: 'approve' | 'skip' | null
  suggestions: { skill: string; question: string; refs: Citation[] }[]
  used: number; limit: number; omitted: number; branches: Branch[]
}
type Snapshot = {
  plan: Plan
  history: Pick<Run, 'id' | 'state' | 'created_at'>[]
  run: Run | null
}

type Command = { path: string; body: object; revision?: number; key: string }
export type Send = (action: 'start' | 'decision' | 'cancel' | 'review', body: object) => void

export function useMining({ ctx, base, lost }: EvidenceProps) {
  const root = base + '/organization/mining'
  const [view, setView] = useState<Snapshot>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [retry, setRetry] = useState<Command>()
  const [planning, setPlanning] = useState(false)
  const owner = useRef<{
    refresh: (id?: string) => Promise<void>
    post: (command: Command) => Promise<void>
  } | null>(null)
  useEffect(() => {
    const controller = new AbortController()
    const signal = AbortSignal.any([ctx.signal, controller.signal])
    let current = ''
    let saving = false
    let seq = 0
    let timer: number
    const denied = (e: unknown) => e instanceof Failure && [401, 403, 404].includes(e.status)
    async function refresh(id = current) {
      if (saving || signal.aborted) return
      clearTimeout(timer)
      const ticket = ++seq
      if (id !== current) {
        setView(undefined)
        setNotice('')
        setRetry(undefined)
        setPlanning(false)
        current = id
      }
      try {
        const next = await api<Snapshot>(root + (id ? '/' + id : ''), { signal })
        if (signal.aborted || ticket !== seq) return
        current = next.run?.id ?? ''
        setView(next)
        setError('')
        timer = window.setTimeout(() => void refresh(), next.run?.state === 'RUNNING' ? 2000 : 12000)
      } catch (e) {
        if (signal.aborted || ticket !== seq) return
        if (denied(e)) return lost()
        setView(undefined)
        if (e instanceof Failure && e.status >= 500) {
          setError('暂时无法读取挖掘进度，4 秒后自动重试。无需重新启动挖掘。')
          timer = window.setTimeout(() => void refresh(), 4000)
        } else {
          setError('无法读取本案挖掘进度。请刷新进度后重试。')
        }
      }
    }
    async function post(command: Command) {
      if (saving || signal.aborted) return
      saving = true
      ++seq
      clearTimeout(timer)
      setBusy(true)
      setNotice('')
      setRetry(undefined)
      let id = current
      try {
        const result = await write<{ id: string }>(
          { ...ctx, signal }, command.path, command.body, command.revision, command.key,
        )
        if (signal.aborted) return
        id = result.id
        setPlanning(false)
      } catch (e) {
        if (signal.aborted) return
        if (denied(e)) return lost()
        if (e instanceof Failure && e.status < 500) {
          setNotice(e.status === 412 ? '运行或依据已变化，请核对最新内容后再决定。' : e.message)
        } else {
          setRetry(command)
          setNotice('未收到操作回执，请先核对运行状态。重试会沿用原操作编号。')
        }
        if (command.path.endsWith('/start') && current === '') setPlanning(false)
      } finally {
        saving = false
        if (!signal.aborted) setBusy(false)
      }
      await refresh(id)
    }
    owner.current = { refresh, post }
    void refresh()
    return () => {
      clearTimeout(timer)
      controller.abort()
      owner.current = null
    }
  }, [ctx.signal, root])

  const send: Send = (action, body) => {
    const run = action === 'start' ? null : view?.run
    const path = root + (run ? '/' + run.id : '') + '/' + action
    if (retry && retry.path === path && JSON.stringify(retry.body) === JSON.stringify(body)) {
      return void owner.current?.post(retry)
    }
    void owner.current?.post({ path, body, revision: run?.revision, key: crypto.randomUUID() })
  }
  return {
    view, busy, error, notice, send, planning, setPlanning,
    retry: retry && (() => void owner.current?.post(retry)),
    refresh: (id?: string) => void owner.current?.refresh(id),
  }
}
