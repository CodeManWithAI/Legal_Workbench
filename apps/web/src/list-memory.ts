import type { Filters, Session } from './api'
import type { Slice } from './Dashboard'

// 案件名称与分页游标只保留在本标签页的内存里，不写进 URL 或磁盘。
type ListMemory = {
  owner: string
  path: string
  filters: Filters
  slice: Slice
  y: number
  restore: boolean
}
let last: ListMemory | undefined
export function forgetList() {
  last = undefined
}
export function lastList(user: Session) {
  if (last?.owner !== user.membership_id) forgetList()
  return last
}
export function rememberList(user: Session, path: string, filters: Filters, slice: Slice) {
  const record = { owner: user.membership_id, path, filters, slice, y: 0, restore: false }
  last = record
  const save = () => {
    record.y = window.scrollY
  }
  window.addEventListener('scroll', save, { passive: true })
  return () => window.removeEventListener('scroll', save)
}
