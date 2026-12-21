import { api, type Matter } from './api'
import { type Context } from './case-api'

export type Person = { owner_id: string; receiver_id: string; display_name: string }
export type Task = {
  title: string
  id: string
  owner_id: string
  state: string
  kind: string
  related_id: string
}
export type Settings = {
  actions: string[]
  manager: boolean
  viewer: string
  people: Person[]
  tasks: Task[]
  limits: Record<string, number>
  formats: string[]
  format_details?: Record<string, { check: boolean; parse: boolean; note?: string }>
  parsing_enabled?: boolean
  grants: Record<string, { levels: string[]; kind: string; ids: string[] }>
}
export type Summary = {
  id: string
  submission_no: string
  state: string
  revision: number
  created_at: string
}
export type Page = { items: Summary[]; next_cursor: string | null }
export type Source = {
  receiver_id: string
  source_type: string
  delivery_channel: string
  copy_kind: string
  received_at: string
  sensitivity: string
  provider_name: string
  provider_org: string
  unknown_reason: string
}
export type Item = Source & {
  id: string
  original_name: string
  size_bytes: number
  sha256: string
  state: string
  revision: number
  item_key: string
  receipt_no: string
  failure_code: string
  file_version_id: string
  source_check: string
  notes: string
  category: string
  receiver_name: string
  read_original: boolean
  organize: boolean
  report: boolean
  duplicate_of_id: string
  prior_item_id: string
  change_reason: string
  reviews?: { decision: string; reason: string; created_at: string }[]
}
export type Batch = Summary & {
  items: Item[]
  mine: boolean
  submitted_at: string
  expires_at: string
  uploader_name: string
}
export type Props = { ctx: Context; item: Matter }
export type Prior = { id: string; batch: string; name: string }

export async function sha(blob: Blob) {
  const hash = await crypto.subtle.digest('SHA-256', await blob.arrayBuffer())
  return Array.from(new Uint8Array(hash), (n) => n.toString(16).padStart(2, '0')).join('')
}
export function write<T>(
  ctx: Context,
  path: string,
  body: object,
  revision?: number,
  key: string = crypto.randomUUID(),
  method: 'PATCH' | 'POST' = 'POST',
) {
  return api<T>(path, {
    signal: ctx.signal,
    token: ctx.user.csrf_token,
    body,
    key,
    revision,
    method,
    active: true,
  })
}
export function size(bytes: number) {
  return bytes >= 1048576 ? (bytes / 1048576).toFixed(1) + ' MiB' : Math.ceil(bytes / 1024) + ' KiB'
}
