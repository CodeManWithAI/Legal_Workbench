import assert from 'node:assert/strict'
import test from 'node:test'
import { caseProgress } from '../apps/web/src/case-progress.ts'

const file = { id: 'A', submission_id: 'receipt', actions: [], source_check: 'CHECKED' }
const count = (records = [], items = [file]) => caseProgress({ items, records, actions: [] })
const row = (kind, fields) => ({ kind, current: true, impact: '', ...fields })

test('来源核对与片段纳入分别统计，只有阅卷权时不引导复核', () => {
  const result = count([], [file, { ...file, id: 'B', source_check: 'UNCHECKED' }])
  assert.equal(result.total, 2)
  assert.equal(result.pending, 1)
  assert.equal(result.checked, 1)
  assert.equal(result.included, 0)
  assert.equal(result.review, undefined)
})

test('片段和条目只统计当前有效版本，受影响条目单列', () => {
  const result = count([
    row('unit', { id: 'u' }),
    row('unit', { id: 'old', current: false }),
    row('material', { state: '已纳入', units: ['u', 'old', 'u'] }),
    row('entry', { state: '已确认' }),
    row('entry', { state: '已确认', impact: '来源待核' }),
    row('entry', { state: '已撤销' }),
  ])
  assert.equal(result.included, 1)
  assert.equal(result.entries, 1)
  assert.equal(result.affected, 1)
})

test('同一命题仅统计一次，已处理冲突与历史版本不列入未处理', () => {
  const result = count([
    row('fact', { prop: 'p', active: false }),
    row('fact', { prop: 'p', active: true, premise: true }),
    row('fact', { prop: 'q', current: false, premise: true }),
    row('issue', { state: '重新核查' }),
    row('issue', { state: '律师已处理' }),
    row('issue', { state: '待核查', current: false }),
  ])
  assert.equal(result.facts, 1)
  assert.equal(result.confirmed, 1)
  assert.equal(result.conflicts, 1)
})
