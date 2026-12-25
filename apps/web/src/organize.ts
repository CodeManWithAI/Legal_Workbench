import type { Context } from './case-api'
import type { Position } from './parsing'
export type Area = { page: number; box: number[] }
export const full: Area = { page: 1, box: [0, 0, 1, 1] }
export type Doc = {
  id: string
  revision: number
  file_version_id: string
  submission_id: string
  submission_no: string
  receipt_no: string
  original_name: string
  sha256: string
  actions: string[]
  provider_name: string
  provider_org: string
  received_at: string
  sensitivity: string
  category: string
  source_check: string
}
export type Mark = Area & { quote: string; quality: string; location?: Position }
export type Part = Mark & {
  file_version_id: string
  id: string
  unit_id: string
  item_id: string
  order?: number
  context?: string
  source: string
  gap?: string
  overlap?: boolean
}
export type Group = {
  summary?: string
  purpose?: string
  title: string
  category: string
  tags: string
  units: string[]
}
export type Row = Mark & {
  origin?: { method: string; gap: string; topic: string }
  active: boolean
  fact: string
  validity: string
  premise: boolean
  id: string
  kind: string
  chain: string
  revision: number
  current: boolean
  state: string
  prior_state?: string
  impact: string
  author: string
  at: string
  previous: string
  items: string[]
  deps: string[]
  topic: string
  unit_id: string
  context: string
  order: number
  gap: string
  overlap: boolean
  source: string
  title: string
  category: string
  tags: string
  reason: string
  field: string
  value: string
  units: string[]
  groups: Group[]
  parts: Part[]
  question: string
  subject: string
  prop: string
  direction: string
  summary?: string
  purpose: string
  ref: string
  statement: string
  amount: string
  support: string
  scope: string
  speaker: string
  event: string
  recorded: string
  identity: string
  dimension: string
  path: string
  uses: string[]
  relation: string
  missing: string
  risk: string
  issue_type: string
  case_pair?: string[]
  kinds?: string[]
  source_type: string
  from_at: string
  to_at: string
  precision: string
  independent: boolean
  origin_key: string
  basis: string
  explanation: string
}
export type Data = {
  conflict_facts?: string[]
  fact_checks?: Record<string, string>
  items: Doc[]
  records: Row[]
  version: string
  manager: boolean
  actions: string[]
}
export type Props = {
  data: Data
  ctx: Context
  base: string
  locate: (ref: string) => void
  go: (doc: string, area?: Area & { location?: Position; quote?: string }) => void
  send: (path: string, body: object, revision?: number) => Promise<string | undefined>
  can: (ids: string[], action: string) => boolean
  busy: boolean
}
export const stamp = (row: Row) =>
  row.author + ' · ' + new Date(row.at).toLocaleString('zh-CN') + ' · v' + row.revision
export const link = 'font-semibold text-teal hover:underline'
export const card = 'rounded-lg border border-line p-4 grid gap-3 min-w-0 break-words'
