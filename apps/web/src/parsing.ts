export type Position = {
  type?: 'page' | 'paragraph' | 'cell' | 'text' | 'message' | 'audio' | 'video'
  page?: number
  x?: number
  y?: number
  w?: number
  h?: number
  line?: number
  start?: number
  end?: number
  sheet?: string
  range?: string
  cell?: string
  row?: number
  column?: number
  table?: number
  paragraph?: number
  path?: string[]
  message_id?: string
  order?: number
  track?: number
  start_ms?: number
  end_ms?: number
  speaker?: string
}
export type Run = {
  id: string
  batch_id: string
  profile?: string
  status: string
  done: number
  total: number
  failed: number
  created_at: string
  previous_id?: string
  revision: number
  can_control: boolean
  can_retry: boolean
  can_resume: boolean
  can_cancel: boolean
  can_reparse: boolean
  reprocess_scope?: 'full' | null
  reason?: string
}
export type Input = {
  item_id: string
  file_version_id: string
  revision: number
  source_revision: number
}
export type FileOption = Input & {
  name: string
  ext: string
  provider?: string
  local_reason?: string
  can_start: boolean
  can_review: boolean
  can_decide: boolean
  runs: Run[]
}
export type Options = {
  enabled: boolean
  items: FileOption[]
  can_start: boolean
  local_only: boolean
  estimated_cost: string
}
export type Health = {
  total: number
  complete: number
  partial: number
  failed: number
  pending: number
  issues: { code: string; count: number }[]
}
export type Review = {
  id: string
  revision: number
  status: string
  claimed_by?: string
  mine: boolean
  history: { action: string; author?: string; text?: string; reason?: string; created_at: string }[]
}
export type Segment = {
  id: string
  location: Position
  review?: Review
  kind?: string
  text?: string
  quality?: {
    method?: string
    confidence?: number | null
    sender?: string
    direction?: string
    recorded_time?: string
    hidden?: boolean
    number_format?: string
  }
  candidates?: { kind: string; label?: string; value: unknown; start?: number; end?: number }[]
  code?: string
  detail?: string
  severity?: string
}
export type Result = Run & {
  item_revision: number
  source_revision: number
  passages: import('./Workflow').Passage[]
  semantic_notes?: import('./SemanticResults').SemanticNote[]
  semantic_usage?: import('./SemanticResults').SemanticUsage | null
  units: Segment[]
  issues: Segment[]
  failed_parts: string[]
  item_id: string
  file_version_id: string
  relations?: {
    id?: string
    revision?: number
    status?: 'CANDIDATE' | 'CONFIRMED' | 'REJECTED'
    can_decide?: boolean
    reason?: string
    kind: string
    label: string
    detail: string
    unit_ids: string[]
    item_ids?: string[]
    run_ids?: string[]
  }[]
  estimated_cost?: string
  actual_cost?: string | null
  usage?: { calls: number; elapsed_ms: number }[]
}
export const runStates: Record<string, string> = {
  PENDING: '等待处理',
  QUEUED: '正在排队',
  RUNNING: '解析中',
  RETRYING: '重试中',
  WAITING: '待恢复',
  BLOCKED: '已暂停',
  SUCCEEDED: '解析完成',
  PARTIAL_SUCCESS: '部分完成',
  CANCELLED: '已取消',
  FAILED: '解析失败',
}
export const active = (r: Run) => ['PENDING', 'QUEUED', 'RUNNING', 'RETRYING'].includes(r.status)
export const inputOf = ({ item_id, file_version_id, revision, source_revision }: FileOption) => ({
  item_id,
  file_version_id,
  revision,
  source_revision,
})
export const inPage = (name: string) => /\.(png|jpg|jpeg|pdf)$/i.test(name)
export const media = (name: string) => /\.(wav|mp3|m4a|mp4)$/i.test(name)
export const sourceName = (s: string) =>
  ({ FIXTURE: '标注样例', MANUAL: '人工录入', AUTO: '自动解析', SUPPLEMENT: '人工补录' })[s] ||
  '待核来源'
export const clock = (ms: number) => {
  const n = Math.floor(ms / 1000)
  return (
    [Math.floor(n / 3600), Math.floor(n / 60) % 60, n % 60]
      .map((x) => String(x).padStart(2, '0'))
      .join(':') +
    '.' +
    String(ms % 1000).padStart(3, '0')
  )
}
export function positionLabel(p?: Position) {
  if (!p) return '位置待核'
  if (p.page) return '第 ' + p.page + ' 页'
  if (p.start_ms != null && p.end_ms != null) {
    return [p.speaker, clock(p.start_ms) + ' – ' + clock(p.end_ms)].filter(Boolean).join(' · ')
  }
  if (p.sheet) return p.sheet + ' · ' + (p.range || p.cell || '表内位置待核')
  if (p.table != null) return '表 ' + p.table + ' · 行 ' + p.row + ' 列 ' + p.column
  if (p.paragraph != null) return [...(p.path || []), '第 ' + p.paragraph + ' 段'].join(' › ')
  if (p.message_id != null) return '消息 ' + (p.order ?? p.message_id)
  if (p.line != null) return '第 ' + p.line + ' 行'
  return '位置待核'
}
export const markLabel = (r: { location?: Position; page: number }) =>
  positionLabel(r.location ?? { page: r.page })
export function pageArea(p: Position) {
  return { page: p.page || 1, box: [p.x ?? 0, p.y ?? 0, p.w ?? 1, p.h ?? 1] }
}
export type Save = (path: string, body: object, revision?: number) => Promise<void>
