export type Session = {
  account_id: string
  membership_id: string
  display_name: string
  firm_name: string
  csrf_token: string
  role: string
  expires_at: string
}
export type Matter = {
  id: string
  case_no: string
  title: string
  case_type: string
  stage: string
  lead_id: string
  lead_name: string
  created_at: string
  goal: string | null
  case_role: string
  status: string
  permission: string
  rules?: import('./CauseRules').Profiles
  cause: string | null
  represented_party: string | null
  revision: number
  actions: string[]
}
export type Listing = { items: Matter[]; next_cursor: string | null; total: number }
export type Filters = { q: string; status: string; case_type: string; cursor?: string }
export const initial: Filters = { q: '', status: '', case_type: '' }

export class Failure extends Error {
  constructor(
    public status: number,
    message: string,
    public rid?: string,
    public code?: string,
  ) {
    super(message)
  }
}

export type PlanProgress = {
  stage: 'compare' | 'group' | 'verify'
  done: number
  total: number
}

async function readPlan<T>(res: Response, update: (progress: PlanProgress) => void): Promise<T> {
  const reader = res.body!.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  try {
    while (true) {
      const chunk = await reader.read()
      if (chunk.done) throw new Failure(503, '整理中断，请重试。')
      buffer += chunk.value
      let end
      while ((end = buffer.indexOf('\n')) >= 0) {
        const part = JSON.parse(buffer.slice(0, end))
        buffer = buffer.slice(end + 1)
        if (part.stage) update(part)
        else if (part.status === 200 && part.result?.data) return part.result.data
        else {
          const { error, request_id } = part.result
          throw new Failure(part.status, error.message, request_id, error.code)
        }
      }
    }
  } finally {
    reader.releaseLock()
  }
}

export async function api<T>(
  path: string,
  opts: {
    method?: 'GET' | 'POST' | 'PATCH' | 'PUT'
    planProgress?: (progress: PlanProgress) => void
    binary?: boolean
    part?: { blob: Blob; sha: string }
    key?: string
    revision?: number
    proof?: string
    token?: string
    body?: object
    active?: boolean
    lab?: boolean
    signal: AbortSignal
  },
): Promise<T> {
  const headers = new Headers()
  if (opts.planProgress) headers.set('Accept', 'application/x-ndjson')
  if (opts.key) headers.set('Idempotency-Key', opts.key)
  if (opts.revision !== undefined) headers.set('If-Match', '"' + opts.revision + '"')
  if (opts.proof) headers.set('X-Step-Up', opts.proof)
  if (opts.token) headers.set('X-CSRF-Token', opts.token)
  if (opts.body) headers.set('Content-Type', 'application/json')
  if (opts.part) {
    headers.set('Content-Type', 'application/octet-stream')
    headers.set('X-Part-SHA256', opts.part.sha)
  }
  if (opts.active) headers.set('X-CaseAxis-Activity', 'user')
  try {
    const res = await fetch((opts.lab ? '/agent-lab' : '') + '/api/v1' + path, {
      credentials: 'same-origin',
      cache: 'no-store',
      method: opts.method ?? (opts.token ? 'POST' : 'GET'),
      body: opts.part?.blob ?? (opts.body && JSON.stringify(opts.body)),
      headers,
      signal: AbortSignal.any([
        opts.signal,
        AbortSignal.timeout(
          path.includes('/organization/retrieval/')
            ? 320000
            : path.endsWith('/check-conflicts') ||
                path.endsWith('/parsing/plan') ||
                path.endsWith('/facts/generate')
                || path.endsWith('/facts/confirm-all')
              ? 240000
              : opts.part || opts.binary
                ? 60000
                : 15000,
        ),
      ]),
    })
    if (opts.binary && res.ok) return (await res.blob()) as T
    if (opts.planProgress && res.ok && res.headers.get('Content-Type')?.includes('application/x-ndjson'))
      return await readPlan<T>(res, opts.planProgress)
    const obj = await res.json()
    if (!res.ok) throw new Failure(res.status, obj.error.message, obj.request_id, obj.error.code)
    return obj.data
  } catch (e) {
    if (e instanceof Failure) throw e
    throw new Failure(503, '服务暂不可用，请稍后重试。')
  }
}
