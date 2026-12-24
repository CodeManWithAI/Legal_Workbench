import { api, Failure, type Matter, type Session } from './api'
import { tabs, type Tab } from './Controls'

export type Person = { member_id: string; display_name: string; roles: string[] }
export type Options = {
  can_create: boolean
  cause_catalog?: import('./CauseRules').Catalog
  pack_admin?: boolean
  evidence_intake?: boolean
  evidence_organization?: boolean
  document_parsing?: boolean
  retrieval?: boolean
  legal_research?: boolean
  agent_lab?: boolean
  evidence_mining?: boolean
  case_reasoning?: boolean
  case_arguments?: boolean
  strategy_comparison?: boolean
  leads: Person[]
  case_types: string[]
  stages: string[]
  filters: string[]
}
export type Member = { id: string; display_name: string; role: string; member_id: string }
export type Grant = {
  id: string
  action: string
  scope: string
  ids: string[]
  levels: string[]
  grantee_id: string
  can_confirm: boolean
  valid_until: string
  state: string
  revision: number
}
export type Entry = {
  id: string
  actor_name: string
  action: string
  outcome: string
  occurred_at: string
  request_id: string
  actor_role: string
  reason_code?: string
  details: {
    permission?: string
    decision?: string
    state?: string
    name?: string
    reason?: string
    fields?: string[]
    pack_count?: number
    paused?: string[]
    revoked?: string[]
    before?: number
    after?: number
    until?: string
    prior_grant_id?: string
  }
}
type Page<T> = { items: T[]; total: number; next_cursor: string | null; case_revision: number }
export type Details = {
  item: Matter
  tab: Tab
  members: Member[]
  grants: Grant[]
  history?: Page<Entry>
  candidates: Person[]
  successors: Person[]
  paged: boolean
  library?: boolean
}
export type Open = (path: string, filters?: import('./api').Filters, notice?: string) => void
export type Context = { user: Session; signal: AbortSignal; open: Open; options: Options }

export async function loadDetails(
  path: string,
  active: boolean,
  signal: AbortSignal,
): Promise<Details> {
  const params = new URLSearchParams(location.search)
  const name = params.get('tab')
  const tab = name === '法律检索' || name === '智能体运行' ? name : (tabs.find((t) => t === name) ?? tabs[0])
  const cursor = params.get('page') ?? ''
  const item = await api<Matter>(path, { active, signal })
  const result: Details = {
    item,
    tab,
    members: [],
    grants: [],
    candidates: [],
    successors: [],
    paged: !!cursor,
  }
  if (item.actions.includes('manage')) result.library = true
  else if (item.actions.includes('library')) result.library = true
  const check = (version: number) => {
    if (version !== item.revision) throw new Failure(412, '案件资料已更新，请重新加载。')
  }
  const all = async <T>(part: string) => {
    const out: T[] = []
    let next = ''
    do {
      const page: Page<T> = await api(
        path + '/' + part + '?limit=100&cursor=' + encodeURIComponent(next),
        { signal },
      )
      check(page.case_revision)
      out.push(...page.items)
      next = page.next_cursor ?? ''
    } while (next)
    return out
  }
  if (tab === '案件概览' || tab === '团队与权限') result.members = await all<Member>('members')
  if (tab === '团队与权限') {
    result.grants = await all<Grant>('grants')
    if (item.actions.includes('manage')) {
      for (const purpose of ['member', 'lead']) {
        const p = await api<{ items: Person[]; revision: number }>(
          path + '/candidates?purpose=' + purpose,
          { signal },
        )
        check(p.revision)
        if (purpose === 'member') result.candidates = p.items
        else result.successors = p.items
      }
    }
  }
  if (tab === '案件概览' || tab === '操作记录') {
    result.history = await api<Page<Entry>>(
      path +
        '/audit?limit=' +
        (tab === '案件概览' ? 5 : 15) +
        '&cursor=' +
        encodeURIComponent(cursor),
      { signal },
    )
    check(result.history.case_revision)
  }
  return result
}

export type Write = {
  path: string
  method?: 'POST' | 'PATCH'
  revision?: number
  payload: object
  review?: { action: string; case_id: string; target_id: string }
}

export async function submit(ctx: Context, change: Write, key: string, password: string) {
  const { signal, user } = ctx
  const common = { signal, token: user.csrf_token, revision: change.revision, key }
  let proof: string | undefined
  if (change.review) {
    const response = await api<{ proof: string }>('/auth/step-up', {
      ...common,
      body: { ...change.review, password, payload: change.payload },
    })
    proof = response.proof
  }
  return api<{ id: string }>(change.path, {
    ...common,
    proof,
    method: change.method ?? 'POST',
    body: change.payload,
  })
}

export const roleNames: Record<string, string> = {
  lead: '主办律师',
  counsel: '协办律师',
  assistant: '律师助理',
}
export const showDate = (s: string) => new Date(s).toLocaleString('zh-CN', { hour12: false })
export function localDate(time: number) {
  return new Date(time - new Date(time).getTimezoneOffset() * 60000).toISOString().slice(0, 16)
}

// 非主办的授权清单由服务端按本人裁剪，避免后台轮询产生额外的拒绝记录。
export async function hasIntakeGrant(
  base: string,
  signal: AbortSignal,
  action?: string | string[],
) {
  let cursor = ''
  do {
    const page: { items: Grant[]; next_cursor: string | null } = await api(
      base + '/grants?limit=100&cursor=' + encodeURIComponent(cursor),
      { signal },
    )
    if (
      page.items.some(
        (g) =>
          g.state === 'active' &&
          (!action || (Array.isArray(action) ? action.includes(g.action) : g.action === action)),
      )
    )
      return true
    if (!page.next_cursor) return false
    cursor = page.next_cursor
  } while (cursor)
  return false
}
