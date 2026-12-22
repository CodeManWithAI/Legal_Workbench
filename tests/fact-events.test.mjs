// Node 24。使用合成命题，检查账本和时间轴共用的投影，不启动服务。
import test from 'node:test'
import assert from 'node:assert/strict'
import { allFacts, factIndex, filterEvents } from '../apps/web/src/factEvents.ts'

const data = {
  items: [{ id: 'doc', received_at: '2020-01-01' }],
  records: [
    { kind: 'entry', parts: [{ id: 'ref', item_id: 'doc' }] },
    { kind: 'proposition', id: 'a', subject: '甲', event: '下周', recorded: '2024-02-28T16:00:00Z' },
    { kind: 'proposition', id: 'b', subject: '甲', event: '2024年2月29日', origin: { topic: '付款' } },
    { kind: 'proposition', id: 'c', event: '2023/2/29' },
    { kind: 'proposition', id: 'd', event: '2023年7月' },
    { kind: 'use', prop: 'b', current: true, ref: 'ref' },
    { kind: 'fact', prop: 'b', current: true, state: '存在争议' },
  ],
}
test('日期不明、相对日期与无效日期单列，月份不补日', () => {
  const sorted = filterEvents(factIndex(data, false).events, allFacts)
  assert.deepEqual(sorted.map(e => e.p.id), ['d', 'b', 'a', 'c'])
  assert.equal(sorted[0].time.label, '2023年7月')
  assert.deepEqual(sorted[2].time, { key: '', label: '下周' })
  assert.equal(sorted[3].time.key, '')
})
test('按材料记录时间排列，未记录时不取事件日期及收件日期', () => {
  const sorted = filterEvents(factIndex(data, true).events, allFacts)
  assert.deepEqual(sorted.filter(e => e.time.key).map(e => e.p.id), ['a'])
})
test('两种口径下主体、主题、原件、核验状态交集一致', () => {
  for (const recorded of [true, false]) {
    const { events } = factIndex(data, recorded)
    assert.equal(filterEvents(events, { ...allFacts, topic: '类型未标注' }).length, 3)
    const filters = { subject: '甲', topic: '付款', source: 'doc', state: '存在争议' }
    assert.deepEqual(filterEvents(events, filters).map(e => e.p.id), ['b'])
    for (const key of Object.keys(filters)) {
      assert.equal(filterEvents(events, { ...filters, [key]: '无匹配' }).length, 0)
    }
  }
})
