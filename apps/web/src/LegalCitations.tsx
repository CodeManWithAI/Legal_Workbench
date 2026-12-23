import { useEffect, useState, type FormEvent } from 'react'
import { showDate } from './case-api'
import { Field, Modal } from './Controls'
import { Badge, Button, Notice, Section } from './ui'

type Draft = { kind: 'law' | 'case'; region: string; as_of: string }
export type Citation = Draft & {
  id: string
  title: string
  authority?: string
  number?: string
  locator?: string
  version?: string
  url?: string
  published?: string
  effective?: string
  expires?: string
  conditions?: string
  similarity?: string
  difference?: string
  conflict: boolean
  revision: number
  current: boolean
  state: string
  issues: string[]
  reviewer: string
  verified_at: string | null
  approved: boolean
}
type Props = {
  rows: Citation[]
  draft: Draft
  busy: boolean
  save: (fields: object, done: (saved: Citation) => void, fail: (error: string) => void) => void
}

const official = new Set([
  'www.gov.cn',
  'gov.cn',
  'npc.gov.cn',
  'www.npc.gov.cn',
  'flk.npc.gov.cn',
  'www.court.gov.cn',
  'court.gov.cn',
  'wenshu.court.gov.cn',
  'rmfyalk.court.gov.cn',
  'gongbao.court.gov.cn',
  'spp.gov.cn',
  'www.spp.gov.cn',
  'www.moj.gov.cn',
])
const pkulaw =
  /^https:\/\/www\.pkulaw\.com\/(?:chl|lar|pfnl)\/[a-fA-F0-9]{8,128}\.html(?:\?way=mcp)?(?:#tiao_\d+)?$/

export function SourceLink({ url, vendor = false }: { url?: string; vendor?: boolean }) {
  if (!url || !URL.canParse(url)) return <span className="text-muted">原文链接缺失</span>
  const u = new URL(url)
  const allowed = vendor
    ? pkulaw.test(url)
    : official.has(u.hostname) &&
      [...u.searchParams.entries()].every(
        ([key, value]) =>
          ['id', 'docId', 'gid', 'index', 'articleId'].includes(key) &&
          /^[a-zA-Z0-9_-]{1,128}$/.test(value),
      )
  if (
    !allowed ||
    u.protocol !== 'https:' ||
    u.username ||
    u.password ||
    u.port ||
    u.pathname === '/' ||
    u.pathname.includes('//')
  ) {
    return <span className="text-muted">原文链接不可用</span>
  }
  return (
    <a
      className="text-teal underline underline-offset-4"
      href={u.href}
      target="_blank"
      rel="noopener noreferrer"
      referrerPolicy="no-referrer"
    >
      {vendor ? '在北大法宝查看' : '核对官方原文'} · {u.hostname}
    </a>
  )
}

function Editor({
  draft,
  busy,
  save,
  previous,
  close,
  done,
}: Omit<Props, 'rows'> & {
  previous?: Citation
  close: () => void
  done: (result: Citation) => void
}) {
  const [kind, setKind] = useState(previous?.kind ?? draft.kind)
  const [error, setError] = useState('')
  const law = kind === 'law'
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const fields = Object.fromEntries(
      [...data.entries()].map(([name, value]) => [name, String(value).trim()]).filter(([, v]) => v),
    )
    setError('')
    save(
      {
        ...fields,
        kind,
        previous_id: previous?.id,
        retain: data.has('retain'),
        verified: data.has('verified'),
        conflict: data.has('conflict'),
      },
      done,
      setError,
    )
  }
  function field(name: keyof Citation, label: string, length = 120, type = 'text') {
    const value = previous?.[name] ?? (name === 'region' || name === 'as_of' ? draft[name] : '')
    return (
      <Field label={label}>
        <input
          className="field min-w-0"
          name={name}
          type={type}
          defaultValue={String(value)}
          maxLength={length}
          required={['title', 'region', 'as_of'].includes(name)}
        />
      </Field>
    )
  }
  return (
    <Modal title={previous ? '更新与核验引用' : '登记公开引用'} close={close}>
      <form onSubmit={submit} autoComplete="off">
        <fieldset disabled={busy} className="grid gap-4 min-w-0">
          <Notice>
            仅手工登记从官方公开原文核对的定位信息。请勿复制法宝返回内容、原文全文或填写本案隐私。标题、地域与时点必填，资料不足时仅登记为待核。
          </Notice>
          {previous && (
            <p>当前为第 {previous.revision} 版。修改后旧版保留，新版须再次打开并核验。</p>
          )}
          <Field label="引用类型">
            <select
              disabled={!!previous}
              value={kind}
              className="field"
              onChange={(e) => setKind(e.target.value as Draft['kind'])}
            >
              <option value="law">法规与司法解释</option>
              <option value="case">类案参考</option>
            </select>
          </Field>
          <div key={kind} className="grid gap-4">
            {field('title', '标题', 160)}
            <div className="grid gap-3 sm:grid-cols-2">
              {field('region', '适用地域', 64)}
              {field('as_of', '适用时点', 10, 'date')}
              {field('authority', law ? '发布机关' : '法院')}
              {field('number', law ? '文号' : '案号')}
              {field('locator', law ? '条款' : '裁判段落')}
              {field('version', '版本', 80)}
              {field('published', law ? '公布日期' : '裁判日期', 10, 'date')}
              {law && field('effective', '生效日期', 10, 'date')}
              {law && field('expires', '失效日期', 10, 'date')}
            </div>
            {law ? (
              field('conditions', '适用条件', 240)
            ) : (
              <>
                {field('similarity', '相似点', 240)}
                {field('difference', '关键差异', 240)}
              </>
            )}
            {field('url', '官方原文链接', 1024, 'url')}
            <p className="text-muted">
              请使用政府、人大、法院、检察院或司法部官网的 HTTPS 原文地址。
            </p>
            {previous?.url && <SourceLink url={previous.url} />}
            <label className="flex items-start gap-2">
              <input type="checkbox" name="conflict" defaultChecked={previous?.conflict} />
              存在版本冲突
            </label>
            <label className="flex items-start gap-2">
              <input type="checkbox" name="verified" />
              我已打开官方原文并逐项核对版本、效力、适用条件与定位信息
            </label>
            <label className="flex items-start gap-2">
              <input type="checkbox" name="retain" required />
              允许留存这些公开定位信息
            </label>
          </div>
          {error && (
            <div role="alert">
              <Notice tone="red">{error}</Notice>
            </div>
          )}
          <div className="flex gap-3 justify-end">
            <Button onClick={close}>取消</Button>
            <Button tone="primary" type="submit">
              保存引用
            </Button>
          </div>
        </fieldset>
      </form>
    </Modal>
  )
}

function RecordView({
  row: r,
  update,
  busy,
}: {
  row: Citation
  update: () => void
  busy: boolean
}) {
  const law = r.kind === 'law'
  return (
    <article className="grid gap-2 rounded-lg border border-line p-4 break-words">
      <div className="flex flex-wrap items-center gap-2">
        <strong>{r.title}</strong>
        <span>第 {r.revision} 版</span>
        <Badge tone={r.approved ? 'green' : r.current ? 'amber' : 'neutral'}>{r.state}</Badge>
        {r.current && (
          <button
            className="ml-auto text-teal underline underline-offset-4"
            onClick={update}
            disabled={busy}
          >
            更新与核验
          </button>
        )}
      </div>
      <p>
        {law ? '发布机关' : '法院'} · {r.authority || '缺失'}　{law ? '文号' : '案号'} ·{' '}
        {r.number || '缺失'}
      </p>
      <p>
        {law ? '条款' : '裁判段落'} · {r.locator || '缺失'}　版本 · {r.version || '缺失'}
      </p>
      <p>
        适用地域 · {r.region}　适用时点 · {r.as_of}　{law ? '公布' : '裁判'}日期 ·{' '}
        {r.published || '缺失'}
      </p>
      {law ? (
        <>
          <p>
            生效 · {r.effective || '缺失'}　失效 · {r.expires || '未提供'}
          </p>
          <p>适用条件 · {r.conditions || '缺失'}</p>
        </>
      ) : (
        <>
          <p>相似点 · {r.similarity || '缺失'}</p>
          <p>关键差异 · {r.difference || '缺失'}</p>
        </>
      )}
      <SourceLink url={r.url} />
      {r.verified_at && (
        <p>
          核验人 · {r.reviewer}　核验时间 · {showDate(r.verified_at)}
        </p>
      )}
      {r.issues.length > 0 && <p className="text-rust">{r.issues.join('、')}</p>}
    </article>
  )
}

export function LegalCitations({ rows, draft, busy, save }: Props) {
  const focus = new URLSearchParams(location.search).get('citation')
  const selected = rows.find(r => r.id === focus)
  useEffect(() => {
    if (selected) document.getElementById('linked-citation')?.focus()
  }, [selected?.id])
  const [edit, setEdit] = useState<{ previous?: Citation }>()
  const [message, setMessage] = useState('')
  function done(result: Citation) {
    setEdit(undefined)
    setMessage('引用已保存 · ' + result.state)
  }
  return (
    <Section
      title="公开引用"
      sub="待核和已替代的版本不能进入批准稿。类案只供参考，不能作为本案事实。"
      action={
        <Button disabled={busy} onClick={() => setEdit({})}>
          登记公开引用
        </Button>
      }
    >
      {edit && (
        <Editor
          draft={draft}
          previous={edit.previous}
          busy={busy}
          save={save}
          done={done}
          close={() => {
            if (!busy) setEdit(undefined)
          }}
        />
      )}
      {message && (
        <div role="status">
          <Notice tone="green">{message}</Notice>
        </div>
      )}
      <div className="grid gap-5 mt-3">
        {(['law', 'case'] as const).map((kind) => {
          const current = rows.filter((r) => r.kind === kind && r.current)
          const old = rows.filter((r) => r.kind === kind && !r.current)
          const render = (row: Citation) => row === selected ? (
            <div key={row.id} id="linked-citation" tabIndex={-1} className="rounded-lg ring-2 ring-teal">
              <RecordView row={row} update={() => setEdit({ previous: row })} busy={busy} />
            </div>
          ) : (
            <RecordView
              key={row.id}
              row={row}
              update={() => setEdit({ previous: row })}
              busy={busy}
            />
          )
          return (
            <section className="grid gap-3 min-w-0" key={kind}>
              <h3 className="font-semibold">
                {kind === 'law' ? '法规与司法解释' : '类案参考'} · {current.length}
              </h3>
              {current.map(render)}
              {old.length > 0 && (
                <details open={old.some(r => r === selected)}>
                  <summary>查看历史版本（{old.length}）</summary>
                  <div className="mt-3 grid gap-3">{old.map(render)}</div>
                </details>
              )}
            </section>
          )
        })}
      </div>
    </Section>
  )
}
