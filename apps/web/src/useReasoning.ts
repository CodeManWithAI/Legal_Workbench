import { useEffect, useRef, useState } from 'react'
import { api, Failure } from './api'
import { write } from './intake-api'
import type { EvidenceProps, Source } from './EvidenceSources'
import type { Citation } from './LegalCitations'

type Person = { owner_id: string; display_name: string }
export type Suggestion = { issue: string; element: string; burden: string; advice: string }
export type Fields = Suggestion & {
  claim: string; gap: string; reason: string
  fact_ids: string[]; support_ids: string[]; counter_ids: string[]; citation_ids: string[]
}
type RecordState = 'DRAFT' | 'CONFIRMED' | 'REJECTED'
export type Row = Fields & {
  id: string; revision: number; state: RecordState | 'STALE'; warnings: string[]
  tasks: (Person & { id: string; title: string; state: string })[]
  reviewer: string; reviewed_at: string | null; decision_reason: string
  history: {
    revision: number; state: RecordState; at: string; reviewer: string
    decision_reason: string; element: string
  }[]
}
export type Board = {
  version: string; claim: string; rows: Row[]
  sources: Source[]; facts: { id: string; text: string; source_ids: string[] }[]
  citations: Pick<Citation, 'id' | 'title' | 'locator' | 'version' | 'url' | 'as_of'>[]
  people: Person[]; suggestions: Suggestion[]
}
export type Save = (action: 'create' | 'edit' | 'decision' | 'task', body: object, row?: Row) => void

export function useReasoning({ base, ctx, lost }: EvidenceProps) {
  const path = base + '/organization/reasoning'
  const [board, setBoard] = useState<Board>()
  const [busy, setBusy] = useState(false)
  const [selected, select] = useState(() => new URLSearchParams(location.search).get('element') ?? '')
  const [editor, edit] = useState<{ row?: Row; suggestion?: Suggestion }>()
  const [error, fail] = useState('')
  const [notice, note] = useState('')
  const actions = useRef<{ read: () => void; save: Save } | null>(null)
  useEffect(() => {
    const controller = new AbortController()
    const signal = AbortSignal.any([ctx.signal, controller.signal])
    const keys = new Map<string, string>()
    let version = ''
    let ticket = 0
    let saving = false
    let timer: number
    const denied = (e: unknown) => e instanceof Failure && [401, 403, 404].includes(e.status)
    async function read() {
      if (saving || signal.aborted) return
      clearTimeout(timer)
      const req = ++ticket
      try {
        const next = await api<Board>(path, { signal })
        if (req !== ticket || signal.aborted) return
        if (version && version !== next.version) {
          edit(undefined)
          note('本案依据或要件已更新，请核对最新版本。')
        }
        version = next.version
        setBoard(next)
        fail('')
        timer = window.setTimeout(read, 15000)
      } catch (e) {
        if (req !== ticket || signal.aborted) return
        if (denied(e)) return lost()
        setBoard(undefined)
        edit(undefined)
        fail('暂时无法读取要件矩阵，请重新载入。')
      } finally {
        if (req === ticket && !signal.aborted) setBusy(false)
      }
    }
    const save: Save = async (action, body, row) => {
      if (saving || signal.aborted || !version) return
      saving = true
      ++ticket
      clearTimeout(timer)
      setBusy(true)
      note('')
      fail('')
      const target = row ? path + '/' + row.id + '/' + action : path
      const payload = { ...body, version }
      const signature = JSON.stringify([target, row?.revision, payload])
      const key = keys.get(signature) ?? crypto.randomUUID()
      keys.set(signature, key)
      try {
        const result = await write<{ id: string }>({ ...ctx, signal }, target, payload, row?.revision, key)
        if (signal.aborted) return
        keys.delete(signature)
        version = ''
        edit(undefined)
        select(row?.id ?? result.id)
        note(action === 'task' ? '已派发补证任务。' : action === 'decision' ? '已记录律师判断。' : '已保存要件草稿。')
      } catch (e) {
        if (signal.aborted) return
        if (denied(e)) return lost()
        if (e instanceof Failure && [409, 412].includes(e.status)) {
          edit(undefined)
          note('依据或要件已变化，请重新核对后提交。')
        } else {
          fail(e instanceof Failure && e.status < 500 ? e.message : '未收到操作回执，请核对后重试。相同内容会沿用原操作编号。')
          setBusy(false)
          timer = window.setTimeout(read, 15000)
          return
        }
      } finally {
        saving = false
      }
      await read()
    }
    actions.current = { read, save }
    void read()
    return () => {
      actions.current = null
      controller.abort()
      clearTimeout(timer)
    }
  }, [ctx.signal, path])
  const save: Save = (...args) => actions.current?.save(...args)
  function open(value?: typeof editor) {
    edit(value)
    note('')
    fail('')
  }
  return { board, busy, selected, select, editor, open, error, notice, save, reload: () => actions.current?.read() }
}
