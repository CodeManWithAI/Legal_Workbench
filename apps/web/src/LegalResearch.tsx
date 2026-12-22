import { useEffect, useRef, useState } from 'react'
import { api, Failure } from './api'
import { localDate, showDate, type Context } from './case-api'
import { write } from './intake-api'
import { Field } from './Controls'
import { Badge, Button, Heading, Notice, Section } from './ui'
import { LegalCitations, SourceLink, type Citation } from './LegalCitations'

type Kind = 'law' | 'case'
type Prices = {
  rates: Partial<Record<Kind, { enabled: boolean; points: number }>>
  reason: string
}
type RequestFields = {
  kind: Kind
  topic: string
  region: string
  as_of: string
  level: 'L1'
  limit: number
}
type Preview = {
  id: string
  query: string
  tool: string
  arguments: object
  state: string
  reason: string
  expires_at: string
  can_send: boolean
  price: number | null
  available: number | null
  gift_expires_at: string | null
  limit: number
}
type Item = {
  kind: Kind
  title: string
  rank: number
  url?: string
  authority?: string
  number?: string
  published?: string
  effective?: string
  expires?: string
  position?: string
  review?: string
}
type Receipt = {
  id: string
  kind: Kind
  tool: string
  price: number | null
  limit: number
  gift_expires_at: string | null
  state: string
  reason: string
  created_at: string
  held: number
  spent: number | null
  items: Item[]
}
type Status = {
  state: string
  reason: string
  configured?: boolean
  topics: string[]
  regions: string[]
  receipts: Receipt[]
  citations: Citation[]
}
const kinds = { law: '法规与司法解释', case: '类案参考' }
const link = 'text-teal underline underline-offset-4 hover:text-pine'
const line = 'rounded-lg border border-line p-4 min-w-0 break-words'
const date = (v: string | null) => (v ? showDate(v) : '未核实')

function PreviewPanel({
  preview,
  fields,
  busy,
  send,
  cancel,
}: {
  preview: Preview
  fields: RequestFields
  busy: boolean
  send: () => void
  cancel: () => void
}) {
  const [copy, setCopy] = useState('')
  const [expired, setExpired] = useState(false)
  const query = useRef<HTMLTextAreaElement>(null)
  useEffect(() => {
    const t = window.setTimeout(
      () => setExpired(true),
      Math.max(Date.parse(preview.expires_at) - Date.now(), 0),
    )
    return () => clearTimeout(t)
  }, [preview.expires_at])
  async function copyTerms() {
    try {
      await navigator.clipboard.writeText(preview.query)
      setCopy('已复制检索词')
    } catch {
      query.current?.select()
      setCopy('已选中，请按 Ctrl+C 复制')
    }
  }
  return (
    <section aria-label="发送预览" className={line + ' grid gap-3 bg-[#f6faf9]'}>
      <div className="flex items-center gap-2 flex-wrap">
        <h3 className="font-bold text-base">发送预览</h3>
        <Badge>{expired ? '已失效' : preview.state}</Badge>
        <span className="text-muted">尚未发送</span>
      </div>
      <p>
        北大法宝 MCP · {kinds[fields.kind]} · {fields.region} · {fields.as_of}
      </p>
      <p className="text-muted">时点用于本地核对。仅下列工具参数发往北大法宝。</p>
      <textarea
        className="field resize-none"
        aria-label="检索词"
        readOnly
        ref={query}
        value={preview.query}
        rows={2}
      />
      <div className="flex flex-wrap items-center gap-3">
        <button className={link} onClick={copyTerms}>
          复制检索词
        </button>
        <span role="status" className="text-muted">
          {copy}
        </span>
      </div>
      <div className="grid gap-1">
        <span>调用工具 · {preview.tool}</span>
        <pre className="bg-white p-3 rounded-lg whitespace-pre-wrap break-all text-xs">
          {JSON.stringify(preview.arguments, null, 2)}
        </pre>
      </div>
      <dl className="grid gap-3 grid-cols-2 sm:grid-cols-3">
        <div>
          <dt className="text-muted">工具报价</dt>
          <dd>{preview.price ?? '未核实'}</dd>
        </div>
        <div>
          <dt className="text-muted">可用赠分</dt>
          <dd>{preview.available ?? '未核实'}</dd>
        </div>
        <div>
          <dt className="text-muted">赠分上限</dt>
          <dd>{preview.limit}</dd>
        </div>
        <div className="col-span-2">
          <dt className="text-muted">赠分到期时间</dt>
          <dd>{date(preview.gift_expires_at)}</dd>
        </div>
      </dl>
      {preview.reason && <Notice>{preview.reason}</Notice>}
      <p className="text-muted">
        {expired
          ? '预览已过期，请重新预览。'
          : '本次确认有效至 ' + date(preview.expires_at) + '。修改条件后需重新预览。'}
      </p>
      <div className="flex flex-wrap gap-3">
        <Button onClick={cancel} disabled={busy}>
          取消预览
        </Button>
        <Button tone="primary" onClick={send} disabled={busy || expired || !preview.can_send}>
          确认发送
        </Button>
      </div>
    </section>
  )
}

function usage(r: Receipt) {
  if (
    r.spent === null &&
    r.held === 0 &&
    ['待确认', '未配置', '未授权', '积分受阻', '已失效', '已取消'].includes(r.state)
  )
    return '未调用'
  return '预留 ' + r.held + ' 分 · 实扣 ' + (r.spent === null ? '待核' : r.spent + ' 分')
}

function ReceiptView({ receipt }: { receipt: Receipt }) {
  return (
    <article className={line + ' grid gap-3'}>
      <div className="flex gap-2 items-center flex-wrap">
        <strong>{kinds[receipt.kind]}</strong>
        <Badge tone={receipt.state === '待对账' ? 'amber' : 'neutral'}>{receipt.state}</Badge>
        <time className="text-muted">{showDate(receipt.created_at)}</time>
      </div>
      <span>
        {receipt.tool} · {usage(receipt)}
      </span>
      <span>
        报价 {receipt.price ?? '未核实'} · 赠分上限 {receipt.limit} · 赠分到期{' '}
        {date(receipt.gift_expires_at)}
      </span>
      <span className="break-all text-xs text-muted">请求号 {receipt.id}</span>
      {receipt.reason && <p>{receipt.reason}</p>}
      {receipt.state === '待对账' && (
        <Notice>请核对平台消费记录。已冻结预留额度，请勿重复提交。</Notice>
      )}
      {receipt.items?.map((item) => (
        <div key={item.rank} className="grid gap-2 border-t border-line pt-3">
          <p className="font-semibold">
            #{item.rank}　{item.title || '标题缺失'}
          </p>
          <p>
            {item.kind === 'law' ? '发布机关' : '法院'} · {item.authority || '缺失'}　
            {item.kind === 'law' ? '文号' : '案号'} · {item.number || '缺失'}
          </p>
          <p>
            {item.kind === 'law' ? '公布日期' : '裁判日期'} · {item.published || '缺失'}
          </p>
          {item.kind === 'law' && (
            <p>
              生效 · {item.effective || '缺失'}　失效 · {item.expires || '未提供'}
            </p>
          )}
          <p>
            {item.kind === 'law' ? '条款' : '裁判段落'} · {item.position || '缺失'}
          </p>
          <SourceLink url={item.url} vendor />
          {item.url && (
            <p className="text-muted">在线查看须遵守平台权限，请先核对详情是否另行收费。</p>
          )}
          <p className="text-muted">{item.review || '待核对原文'}</p>
        </div>
      ))}
    </article>
  )
}

export function LegalResearch({ ctx, path }: { ctx: Context; path: string }) {
  const base = path + '/legal'
  const [status, setStatus] = useState<Status>()
  const [error, setError] = useState('')
  const [retry, newAttempt] = useState(0)
  useEffect(() => {
    let live = true
    let running = false
    async function check() {
      if (running) return
      running = true
      try {
        const next = await api<Status>(base + '/status', { signal: ctx.signal })
        if (!live || ctx.signal.aborted) return
        setStatus(next)
        setError('')
      } catch (e) {
        if (!live || ctx.signal.aborted) return
        setStatus(undefined)
        setError('无法确认当前权限，请重新载入。')
        if (e instanceof Failure && [401, 403, 404].includes(e.status)) ctx.open('/cases')
      } finally {
        running = false
      }
    }
    void check()
    const timer = window.setInterval(check, 10000)
    return () => {
      live = false
      clearInterval(timer)
    }
  }, [base, ctx.signal, retry])
  function refresh() {
    newAttempt((v) => v + 1)
  }
  function lost() {
    setStatus(undefined)
    ctx.open('/cases')
  }
  if (!status)
    return (
      <Notice>
        {error || '正在核对主办权限…'}{' '}
        {error && (
          <button className={link} onClick={refresh}>
            重新载入
          </button>
        )}
      </Notice>
    )
  return <ResearchDesk ctx={ctx} base={base} status={status} refresh={refresh} lost={lost} />
}

function ResearchDesk({
  ctx,
  base,
  status,
  refresh,
  lost,
}: {
  ctx: Context
  base: string
  status: Status
  refresh: () => void
  lost: () => void
}) {
  const [draft, setDraft] = useState<RequestFields>({
    kind: 'law',
    region: status.regions[0],
    topic: status.topics[0],
    as_of: localDate(Date.now()).slice(0, 10),
    level: 'L1',
    limit: 1,
  })
  const [publicOnly, setPublicOnly] = useState(false)
  const [preview, setPreview] = useState<Preview>()
  const [balance, setBalance] = useState<{ total: number | null; reason: string }>()
  const [prices, setPrices] = useState<Prices>()
  useEffect(() => {
    if (!status.configured) {
      setPrices(undefined)
      setBalance(undefined)
    }
  }, [status.configured])
  const [receipt, setReceipt] = useState<Receipt>()
  const [busy, setBusy] = useState('')
  const [notice, setNotice] = useState('')
  const lock = useRef(false)
  const mounted = useRef(true)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])
  const active = () => mounted.current && !ctx.signal.aborted
  function denied(e: unknown) {
    if (e instanceof Failure && [401, 403, 404].includes(e.status)) {
      lost()
      return true
    }
    return false
  }
  async function run<T>(
    action: string,
    task: () => Promise<T>,
    done: (value: T) => void,
    fail: (message: string) => void = setNotice,
  ) {
    if (lock.current) return
    lock.current = true
    setBusy(action)
    setNotice('')
    try {
      const value = await task()
      if (active()) done(value)
    } catch (e) {
      if (!active() || denied(e)) return
      fail(
        action === '确认发送'
          ? '未取得有效回执，请刷新查询记录核对，勿重复发送。'
          : e instanceof Failure
            ? e.message
            : '操作未完成，请刷新。',
      )
      refresh()
    } finally {
      lock.current = false
      if (active()) setBusy('')
    }
  }
  function invalidate() {
    if (!preview) return
    setPreview(undefined)
    void run(
      '取消预览',
      () => write<Receipt>(ctx, base + '/cancel', { preview_id: preview.id }),
      (r) => {
        setNotice(r.state === '已取消' ? '预览已取消，未发送检索请求。' : r.reason)
        refresh()
      },
    )
  }
  function change(values: Partial<RequestFields>) {
    invalidate()
    setDraft({ ...draft, ...values })
  }
  function prepare() {
    if (!publicOnly) return
    void run('预览', () => write<Preview>(ctx, base + '/preview', draft), setPreview)
  }
  function send() {
    if (!publicOnly || !preview?.can_send || !(Date.parse(preview.expires_at) > Date.now())) return
    setPreview(undefined)
    setReceipt(undefined)
    setBalance(undefined)
    void run(
      '确认发送',
      () =>
        write<Receipt>(ctx, base + '/confirm', {
          ...draft,
          preview_id: preview.id,
          confirmed: true,
        }),
      (r) => {
        setReceipt(r)
        refresh()
      },
    )
  }
  function getBalance() {
    setBalance(undefined)
    void run(
      '核对账户积分',
      () => write<{ total: number | null; reason: string }>(ctx, base + '/balance', {}),
      setBalance,
    )
  }
  function getPrices() {
    setPrices(undefined)
    void run('核对检索单价', () => write<Prices>(ctx, base + '/prices', {}), setPrices)
  }
  const disabled = !!busy
  const selected = receipt && status.receipts.find((r) => r.id === receipt.id)
  return (
    <div className="grid gap-4 min-w-0">
      <Heading
        title="法律检索"
        sub="查找法规、司法解释与类案。法律资料与本案证据分别管理。"
        action={
          <Button onClick={refresh} disabled={disabled}>
            刷新查询记录
          </Button>
        }
      />
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1.8fr)_minmax(0,1fr)] items-start">
        <Section title="检索条件" sub="只选公开法律问题。预览在本机完成，不会上传案卷或证据包。">
          <form
            className="grid gap-4"
            onSubmit={(e) => {
              e.preventDefault()
              prepare()
            }}
          >
            <fieldset disabled={disabled} className="grid gap-4 min-w-0">
              <Field label="检索类型">
                <select
                  className="field"
                  value={draft.kind}
                  onChange={(e) => change({ kind: e.target.value as Kind })}
                >
                  {Object.entries(kinds).map(([key, txt]) => (
                    <option key={key} value={key}>
                      {txt}
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="法律问题">
                <select
                  className="field"
                  value={draft.topic}
                  onChange={(e) => change({ topic: e.target.value })}
                >
                  {status.topics.map((t) => (
                    <option key={t}>{t}</option>
                  ))}
                </select>
              </Field>
              <div className="grid sm:grid-cols-3 gap-3">
                <Field label="适用地域">
                  <select
                    className="field"
                    value={draft.region}
                    onChange={(e) => change({ region: e.target.value })}
                  >
                    {status.regions.map((t) => (
                      <option key={t}>{t}</option>
                    ))}
                  </select>
                </Field>
                <Field label="适用时点">
                  <input
                    className="field min-w-0"
                    required
                    type="date"
                    min="1900-01-01"
                    max={localDate(Date.now()).slice(0, 10)}
                    value={draft.as_of}
                    onChange={(e) => change({ as_of: e.target.value })}
                  />
                </Field>
                <Field label="本次赠分上限">
                  <input
                    className="field"
                    type="number"
                    min={1}
                    max={10000}
                    step={1}
                    required
                    value={draft.limit || ''}
                    onChange={(e) => change({ limit: Number(e.target.value) })}
                  />
                </Field>
              </div>
              <p className="text-muted">
                上限由你设定，仅允许使用赠分。购买积分和现金支出上限均为 0。
              </p>
              <label className="flex gap-2 items-center">
                <input
                  type="checkbox"
                  checked={publicOnly}
                  onChange={(e) => {
                    invalidate()
                    setPublicOnly(e.target.checked)
                  }}
                />
                仅含公开通用条件（L1）
              </label>
              {!preview && (
                <div>
                  <Button tone="primary" type="submit" disabled={disabled || !publicOnly}>
                    预览发送内容
                  </Button>
                </div>
              )}
            </fieldset>
          </form>
          {preview && (
            <div className="mt-4">
              <PreviewPanel
                key={preview.id}
                preview={preview}
                fields={draft}
                busy={disabled}
                cancel={invalidate}
                send={send}
              />
            </div>
          )}
          <div role="status">
            {busy && <p className="mt-3 text-muted">{busy}处理中…</p>}
            {notice && <p className="mt-3 text-rust">{notice}</p>}
          </div>
        </Section>
        <Section
          title="北大法宝 MCP"
          action={<Badge tone={status.configured ? 'neutral' : 'amber'}>{status.state}</Badge>}
        >
          <div className="grid gap-3">
            {status.reason && <p>{status.reason}</p>}
            {status.configured && (
              <>
                <p className="text-muted">
                  每次仅查询所选账户信息，不发送检索条件。总余额不能证明可用赠分。
                </p>
                <Button disabled={disabled || !!preview} onClick={getBalance}>
                  核对账户积分
                </Button>
                {balance && (
                  <Notice>
                    账户总积分 {balance.total ?? '未知'}　{balance.reason}
                  </Notice>
                )}
                <Button disabled={disabled || !!preview} onClick={getPrices}>
                  核对检索单价
                </Button>
                {prices && (
                  <section aria-label="本次查价" className="grid gap-2 text-sm" aria-live="polite">
                    {(['law', 'case'] as const).map((kind) => {
                      const rate = prices.rates[kind]
                      return (
                        <p key={kind}>
                          {kind === 'law' ? '法规' : '类案'}关键词检索 ·{' '}
                          {rate
                            ? `${rate.enabled ? '已开通' : '不可用'} · ${rate.points} 分/次`
                            : '未核实'}
                        </p>
                      )
                    })}
                    <p className="text-muted">{prices.reason}</p>
                  </section>
                )}
              </>
            )}
            <div className="border-t border-line pt-3 grid gap-2">
              <h3 className="font-bold">手动检索</h3>
              <p className="text-muted">
                可复制预览中的检索词，自行核对平台费用后再查询。打开官网不携带检索条件。
              </p>
              <a
                className={link}
                href="https://www.pkulaw.com/"
                target="_blank"
                rel="noopener noreferrer"
                referrerPolicy="no-referrer"
              >
                前往北大法宝官网
              </a>
            </div>
          </div>
        </Section>
      </div>
      <Section
        title="查询记录"
        sub="最多显示 50 条记录，优先列出待对账项。查看回执不会重新发送请求。法宝返回内容仅限在线查看，不随回执保存。"
      >
        {receipt && (
          <ReceiptView
            receipt={
              selected && receipt.state === '待对账' && selected.state !== '待对账'
                ? selected
                : receipt
            }
          />
        )}
        {!receipt && !status.receipts.length && <p className="text-muted">暂无查询记录</p>}
        {status.receipts
          .filter((r) => r.id !== receipt?.id && r.id !== preview?.id)
          .map((r) => (
            <div key={r.id} className="border-t border-line py-3 flex flex-wrap items-center gap-3">
              <time>{showDate(r.created_at)}</time>
              <span>{kinds[r.kind]}</span>
              <Badge>{r.state}</Badge>
              <span>{usage(r)}</span>
              <button
                className={link + ' ml-auto'}
                disabled={disabled}
                onClick={() =>
                  void run(
                    '查看回执',
                    () => api<Receipt>(base + '/receipts/' + r.id, { signal: ctx.signal }),
                    setReceipt,
                  )
                }
              >
                查看回执
              </button>
            </div>
          ))}
      </Section>
      <LegalCitations
        rows={status.citations}
        draft={draft}
        busy={disabled}
        save={(fields, done, fail) =>
          void run(
            '保存引用',
            () => write<Citation>(ctx, base + '/citations', fields),
            (saved) => {
              refresh()
              done(saved)
            },
            fail,
          )
        }
      />
    </div>
  )
}
