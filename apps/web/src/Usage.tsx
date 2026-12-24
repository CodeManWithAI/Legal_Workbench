import { useEffect, useState } from 'react'
import { api, Failure, type Matter } from './api'
import { showDate, type Context } from './case-api'
import { runStates } from './parsing'
import { Button, Heading, Section, Notice, Empty } from './ui'
import { BudgetWarning, type Policy } from './SemanticPolicy'

type Cost = { settled: string; reserved: string; pending: string }
type Local = {
  actual_cost: string | null
  items: {
    id: string
    name: string
    created_at: string
    state: string
    calls: number
    dispatches?: number
    elapsed_ms: number
  }[]
}

export function Usage({ item, ctx }: { item: Matter; ctx: Context }) {
  const [local, setLocal] = useState<Local>()
  const [cost, setCost] = useState<Cost>()
  const [semantic, setSemantic] = useState<Policy>()
  const [unavailable, setUnavailable] = useState(false)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const path = '/cases/' + item.id
  const manager = item.actions.includes('manage')
  useEffect(() => {
    const { signal, open } = ctx
    if (!manager) return
    async function read<T>(suffix: string, save: (value: T) => void | Promise<void>) {
      try {
        const data = await api<T>(path + suffix, { signal })
        if (!signal.aborted) await save(data)
      } catch (e) {
        if (signal.aborted) return
        if (e instanceof Failure && [401, 403].includes(e.status)) return open('/cases?view=usage')
        if (suffix === '/semantic-policy') {
          setUnavailable(true)
          return
        }
        if (e instanceof Failure && e.status === 404) return
        setError('部分记录读取失败，请刷新重试。')
      }
    }
    void Promise.all([
      read<Local>('/parsing/usage', setLocal),
      read<Policy>('/semantic-policy', setSemantic),
      read<{ items: { can_view_cost: boolean }[] }>('/ai-runs', async (data) => {
        if (data.items.some((r) => r.can_view_cost)) await read<Cost>('/ai-usage', setCost)
      }),
    ]).then(() => {
      if (!signal.aborted) setLoading(false)
    })
  }, [ctx, manager, path])
  const rows = local?.items ?? []
  return (
    <div className="grid gap-5 min-w-0">
      <Heading
        title="成本与用量"
        sub={item.title + ' · ' + item.case_no}
        action={<Button onClick={() => ctx.open(path)}>打开案件</Button>}
      />
      {!manager ? (
        <Notice>仅本案主办可查看费用与用量。</Notice>
      ) : (
        <>
          {loading && <p role="status">正在读取用量…</p>}
          {error && <Notice>{error}</Notice>}
          {!loading && !error && !local && !cost && !semantic && !unavailable && <Empty>暂无可查看的用量记录</Empty>}
          {local && (
            <Section
              title={rows.some(r => r.dispatches !== undefined) ? "材料解析" : "本地解析"}
              sub="包含可见材料的历次解析与重试。调用耗时按次累加，不含排队时间。"
            >
              {rows.length ? (
                <>
                  <dl className="grid grid-cols-2 lg:grid-cols-4 gap-3 mb-5">
                    {[
                      ['实际外部费用', local.actual_cost === null ? '待核对服务账单' : '¥' + local.actual_cost],
                      ['解析任务', rows.length + ' 项'],
                      ['本地调用', rows.reduce((n, r) => n + r.calls, 0) + ' 次'],
                      [
                        '累计调用耗时',
                        (rows.reduce((n, r) => n + r.elapsed_ms, 0) / 1000).toFixed(2) + ' 秒',
                      ],
                    ].map(([label, value]) => (
                      <div key={label} className="rounded-lg bg-paper p-4">
                        <dt className="text-muted">{label}</dt>
                        <dd className="mt-2 text-xl font-bold tabular-nums text-teal">{value}</dd>
                      </div>
                    ))}
                  </dl>
                  <div className="overflow-auto">
                    <table className="w-full text-left">
                      <thead>
                        <tr>
                          <th>材料名称</th>
                          <th>提交时间</th>
                          <th>状态</th>
                          <th>调用次数</th>
                          <th>累计耗时</th>
                        </tr>
                      </thead>
                      <tbody>
                        {rows.map((r) => (
                          <tr key={r.id} className="border-t border-line">
                            <td data-label="材料名称" className="break-all">
                              {r.name}
                              {r.dispatches !== undefined && <small className="block text-muted">外部派发登记 {r.dispatches} 次</small>}
                            </td>
                            <td data-label="提交时间">{showDate(r.created_at)}</td>
                            <td data-label="状态">{runStates[r.state] ?? r.state}</td>
                            <td data-label="调用次数">{r.calls}</td>
                            <td data-label="累计耗时">{r.elapsed_ms} 毫秒</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </>
              ) : (
                <Empty>本案暂无解析任务</Empty>
              )}
            </Section>
          )}
          {semantic && (
            <Section title="本案语义辅助费用" sub="仅统计本案业务语义任务。待核对金额已计入预留，不含本地解析和隔离测试。">
              <div className="flex flex-wrap gap-4 tabular-nums">
                <span>已结算 ¥{semantic.settled}</span>
                <span>已预留 ¥{semantic.reserved}</span>
                <span>其中待核对 ¥{semantic.pending}</span>
              </div>
              <p className="mt-3 text-muted">每案上限 ¥{semantic.case_limit} · 每件上限 ¥{semantic.item_limit}</p>
              <BudgetWarning level={semantic.warning} />
            </Section>
          )}
          {unavailable && <Notice>暂时无法读取本案语义辅助费用，请稍后刷新核对。</Notice>}
          {cost && (
            <Section
              title="本案当前任期内的任务费用"
              sub="隔离测试任务单独统计，待核对金额包含在预留中。"
            >
              <div className="flex flex-wrap gap-6 tabular-nums">
                <span>已结算 ¥{cost.settled}</span>
                <span>已预留 ¥{cost.reserved}</span>
                <span>其中待核对 ¥{cost.pending}</span>
              </div>
            </Section>
          )}
          <div>
            <Button onClick={() => ctx.open(path + '?view=usage')}>刷新用量</Button>
          </div>
        </>
      )}
    </div>
  )
}
