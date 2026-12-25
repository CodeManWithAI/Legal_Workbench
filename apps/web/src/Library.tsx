import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { api, Failure } from './api'
import { Badge, Button, Notice, Section } from './ui'
import { type Props as IntakeProps, write } from './intake-api'
import {
  type Doc,
  type Area,
  type Part,
  type Props,
  type Row,
  type Data,
  type Mark,
  stamp,
  link,
  card,
  full,
} from './organize'
import { Guide, type ArrangementSeed } from './Workflow'
import { Drafts, Entries } from './Arrangement'
import { Ledger } from './Ledger'
import { Preview } from './Preview'
import { inPage, markLabel, pageArea, sourceName, type Position } from './parsing'
import { ParsedSource } from './ParsedSource'
import { Parsing } from './ParsingPane'
import { Retrieval } from './Retrieval'
import { EvidenceGraph } from './EvidenceGraph'
import { courtStage, type CourtStage } from './court'

const MockCourt = lazy(() => import('./MockCourt'))
const EvidenceMining = lazy(() => import('./EvidenceMining'))
const Reasoning = lazy(() => import('./Reasoning'))
const Arguments = lazy(() => import('./Arguments'))

const originals = '原始文件',
  parsing = '解析与复核',
  entries = '证据条目'
const filters = {
  batch: '批次',
  source: '来源',
  date: '接收日期',
  person: '主体',
  type: '类型',
  tag: '标签',
  quality: '质量',
  state: '审核状态',
}
const param = (k: string) => new URLSearchParams(location.search).get(k) || ''
const input = 'field !py-2'

export function Library({ ctx, item }: IntakeProps) {
  const base = '/cases/' + item.id,
    root = base + '/organization'
  const preference = ['caseaxis-library', ctx.user.membership_id, item.id].join('/')
  const initial = localStorage.getItem(preference)
  const direct = param('view')
  const canMine = ctx.options.evidence_mining && item.actions.includes('manage')
  const canReason = ctx.options.case_reasoning && item.actions.includes('manage')
  const canPractice = item.status === '办理中' && item.actions.includes('manage')
  const canArgue = ctx.options.case_arguments && canPractice
  const [stage, setStage] = useState(() => courtStage(param('stage')))
  const [axis, setAxis] = useState(param('mode') === 'timeline')
  useEffect(() => {
    const sync = () => setAxis(param('mode') === 'timeline')
    window.addEventListener('librarychange', sync)
    return () => window.removeEventListener('librarychange', sync)
  }, [])
  const [view, setView] = useState(
    ctx.options.document_parsing && param('parse')
      ? parsing
      : [
            originals,
            entries,
            '拆分与归并',
            '事实账本',
            '来源分组',
            '冲突核查',
            ...(ctx.options.document_parsing ? [parsing] : []),
            ...(ctx.options.retrieval ? ['本案检索', '证据图谱'] : []),
            ...(canMine ? ['证据挖掘'] : []),
            ...(canReason ? ['要件矩阵'] : []),
            ...(canPractice ? ['模拟法庭'] : []),
            ...(canArgue ? ['法律论证'] : []),
          ].includes(direct)
        ? direct
        : param('item')
          ? originals
          : initial === entries || initial === originals
            ? initial
            : item.case_role === 'assistant'
              ? originals
              : entries,
  )
  const [data, setData] = useState<Data>()
  const [seed, setSeed] = useState<ArrangementSeed>()
  const [focus, setFocus] = useState(param('item'))
  const [parseNav, advance] = useState(0)
  const [basis, setBasis] = useState('')
  const [targetFact, setTargetFact] = useState(param('proposition'))
  const [filterItem, narrow] = useState('')
  const [fullEntries, setFullEntries] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [selected, select] = useState(param('item'))
  const [area, setArea] = useState<Area>(full)
  const [position, setPosition] = useState<{ location?: Position; quote?: string }>({})
  const [back, setBack] = useState('')
  const [predicate, filter] = useState<Record<string, string>>({})
  const [found, setFound] = useState<string[]>()
  const [epoch, bump] = useState(0)
  const seq = useRef(0)
  const restoreFocus = useRef<HTMLElement | null>(null)
  const [draftEpoch, restartDraft] = useState(0)
  useEffect(() => {
    if (!back && !['事实账本', '来源分组', '冲突核查'].includes(view)) setBasis('')
  }, [view, back])
  const keys = useRef(new Map<string, string>())
  const post = (body: object) =>
    api<Data>(root + '/search', { body, signal: ctx.signal, token: ctx.user.csrf_token })
  const clear = (msg: string) => {
    seq.current++
    setData(undefined)
    setBasis('')
    setFocus('')
    setSeed(undefined)
    narrow('')
    setError(msg)
    setFound(undefined)
    select('')
    setArea(full)
    setPosition({})
    filter({})
    setBack('')
    setMessage('')
  }
  function fail(e: unknown) {
    if (ctx.signal.aborted) return
    const err = e as Failure
    if (err.status === 401) return ctx.open('/cases')
    const msg = err.message || '读取失败，请重试。'
    if (err.status === 412) {
      clear(msg)
      return
    }
    if ([409, 422, 400].includes(err.status)) {
      setMessage(msg)
      return
    }
    clear(msg)
  }
  async function reload() {
    const s = ++seq.current
    try {
      const next = await post({ view: 'workspace' })
      if (ctx.signal.aborted || seq.current !== s) return
      setData(next)
      setError('')
    } catch (e) {
      if (seq.current === s) fail(e)
    }
  }
  useEffect(() => {
    void reload()
    return () => {
      seq.current++
    }
  }, [ctx.signal, epoch])
  const page = back || view
  useEffect(() => {
    if (!data || busy || view === parsing) return
    let live = true
    const check = async () => {
      const s = seq.current
      try {
        const next = await post({ view: 'workspace' })
        if (!live || s !== seq.current || ctx.signal.aborted) return
        if (next.version !== data.version || (page === '模拟法庭' && !next.manager)) {
          clear('材料或权限已更新，请重新载入。')
        }
      } catch (e) {
        if (live && s === seq.current) fail(e)
      }
    }
    const t = setInterval(check, 15000)
    const resume = () => { if (!document.hidden) void check() }
    if (page === '模拟法庭') {
      window.addEventListener('focus', resume)
      document.addEventListener('visibilitychange', resume)
    }
    return () => {
      live = false
      clearInterval(t)
      window.removeEventListener('focus', resume)
      document.removeEventListener('visibilitychange', resume)
    }
  }, [data, busy, view, page])
  const { query = '', ...criteria } = predicate
  useEffect(() => {
    let live = true
    if (!data || ![originals, entries].includes(view) || !Object.values(predicate).some(Boolean)) {
      setFound(undefined)
      return
    }
    setFound([])
    const timer = setTimeout(async () => {
      try {
        const all: string[] = []
        let cursor = ''
        do {
          const res = (await post({
            view: view === originals ? 'items' : 'entries',
            query,
            filters: criteria,
            cursor,
            limit: 100,
          })) as Data & { next_cursor: string }
          if (!live || ctx.signal.aborted) return
          all.push(...res.items.map((x) => x.id))
          cursor = res.next_cursor
        } while (cursor)
        setFound(all)
      } catch (e) {
        if (live) fail(e)
      }
    }, 240)
    return () => {
      live = false
      clearTimeout(timer)
    }
  }, [data, predicate, view])
  function arrangeFrom(scope: ArrangementSeed) {
    setFocus(scope.item)
    if (
      !data?.items
        .find((d) => d.id === scope.item)
        ?.actions.some((a) => ['edit_split', 'confirm_split'].includes(a))
    ) {
      switchTo(originals)
      setMessage('已纳入，请交由有权成员继续整理。')
      return
    }
    const previous = data.records.find(
      (x) =>
        x.items.includes(scope.item) &&
        x.topic === '拆分' &&
        x.current &&
        !x.impact &&
        x.state !== '已确认',
    )
    restartDraft((n) => n + 1)
    setSeed(previous ? { item: scope.item, draft: previous.id, groups: previous.groups } : scope)
    switchTo('拆分与归并')
    setMessage(
      previous
        ? '已纳入，继续在办草稿。请核对是否需要加入新片段。'
        : '已纳入，请核对草稿和原文范围。',
    )
  }
  function navigate(next: string, id: string, preview = false, unit = '') {
    switchTo(next)
    setFocus(id)
    if (next === parsing) {
      const url = new URL(location.href)
      url.searchParams.delete('run')
      if (unit) url.searchParams.set('unit', unit)
      if (id) url.searchParams.set('item', id)
      else url.searchParams.delete('item')
      if (preview) url.searchParams.set('parse', 'preview')
      history.replaceState(null, '', url)
      advance((n) => n + 1)
    } else if (next === originals) {
      select(id)
      setArea(full)
      setPosition({})
    } else if (next === entries) narrow(id)
  }
  // 同案内切换沿用已有状态，避免重建草稿或丢失账本筛选。
  useEffect(() => {
    function handle(event: Event) {
      if (!data) return
      event.preventDefault()
      if (busy) return
      const url = new URL((event as CustomEvent<string>).detail, location.href)
      const next = url.searchParams.get('view')
      if (!next) return
      switchTo(next, url.searchParams.get('mode') === 'timeline', '', courtStage(url.searchParams.get('stage')))
      window.scrollTo(0, 0)
    }
    window.addEventListener('librarynavigate', handle)
    return () => window.removeEventListener('librarynavigate', handle)
  })
  function switchTo(next: string, timeline = false, element = '', step: CourtStage = '庭前准备') {
    setTargetFact('')
    narrow('')
    seq.current++
    if (next === entries) setFullEntries(false)
    if (next === originals || next === entries) localStorage.setItem(preference, next)
    setView(next)
    const url = new URL(location.href)
    url.searchParams.set('view', next)
    if (next === '模拟法庭') {
      setStage(step)
      url.searchParams.set('stage', step)
    } else url.searchParams.delete('stage')
    url.searchParams.delete('proposition')
    if (element) url.searchParams.set('element', element)
    else url.searchParams.delete('element')
    if (timeline) url.searchParams.set('mode', 'timeline')
    else url.searchParams.delete('mode')
    url.searchParams.delete('filter')
    url.searchParams.delete('unit')
    if (next === parsing) {
      url.searchParams.set('parse', 'open')
      if (
        focus &&
        data?.items.some(
          (d) =>
            d.id === focus &&
            d.actions.some((a) =>
              ['verify_material', 'edit_split', 'verify_fact', 'confirm_split'].includes(a),
            ),
        )
      )
        url.searchParams.set('item', focus)
    } else {
      url.searchParams.delete('parse')
      url.searchParams.delete('run')
      url.searchParams.delete('item')
    }
    history.replaceState(null, '', url)
    window.dispatchEvent(new Event('librarychange'))
    if (view === parsing && next !== parsing) {
      setData(undefined)
      void reload()
    }
    select('')
    setBack('')
    filter({})
    setFound(undefined)
    setMessage('')
  }
  // 已确认引用必须先由服务端重新授权并写入审计，不能使用工作台缓存的位置。
  async function locate(ref: string) {
    if (busy || ctx.signal.aborted) return
    const s = ++seq.current
    try {
      const { part, original, history } = await api<{
        part: Part
        original: Doc
        history: boolean
      }>(root + '/refs/' + encodeURIComponent(ref), { active: true, signal: ctx.signal })
      if (s !== seq.current || ctx.signal.aborted) return
      const doc = data?.items.find((i) => i.id === original.id)
      if (
        !doc ||
        part.id !== ref ||
        part.item_id !== doc.id ||
        part.file_version_id !== original.file_version_id ||
        original.file_version_id !== doc.file_version_id ||
        original.sha256 !== doc.sha256
      ) {
        clear('原件版本已变化，请重新载入。')
        return
      }
      setMessage(history ? '正在查看历史引用所指的原件位置。' : '')
      go(doc.id, part)
    } catch (e) {
      if (s === seq.current) fail(e)
    }
  }
  function go(id: string, pos: Area & { location?: Position; quote?: string } = full) {
    seq.current++
    if (!back) {
      restoreFocus.current =
        document.activeElement instanceof HTMLElement ? document.activeElement : null
      if (view !== originals) setBack(view)
    }
    setView(originals)
    select(id)
    setFocus(id)
    setArea(pos.location ? pageArea(pos.location) : { page: pos.page, box: pos.box })
    setPosition({ location: pos.location, quote: pos.quote })
    requestAnimationFrame(() => document.getElementById('original')?.focus())
  }
  async function send(path: string, body: object, revision?: number) {
    if (busy || ctx.signal.aborted) return
    setBusy(true)
    setMessage('')
    seq.current++
    const signature = JSON.stringify([path, body, revision])
    const key = keys.current.get(signature) || crypto.randomUUID()
    keys.current.set(signature, key)
    try {
      const result = await write<{
        id: string
        generated?: number
        confirmed?: number
        model_groups?: number
        evaluated?: number
        covered?: number
      }>(ctx, root + '/' + path, body, revision, key)
      if (ctx.signal.aborted) return
      keys.current.delete(signature)
      await reload()
      setMessage(
        result.confirmed !== undefined
          ? '已保存，共确认 ' + result.confirmed + ' 条事实。可在事实修订历史中逐条核对。'
          : result.generated !== undefined
          ? '已新增 ' +
              result.generated +
              ' 条事实候选，其中本地模型辅助 ' +
              result.model_groups +
              ' 条。已跳过 ' +
              result.covered +
              ' 处已有依据。' +
              (result.generated && !result.evaluated ? '模型未返回结果，本次仅用规则。' : '')
          : '已保存，可在历史记录中核对。',
      )
      return result.id
    } catch (e) {
      fail(e)
    } finally {
      setBusy(false)
    }
  }
  if (error)
    return (
      <Notice tone="red">
        {error}　<Button onClick={() => bump((x) => x + 1)}>重新载入</Button>
      </Notice>
    )
  if (!data) return <p role="status">正在核对材料权限…</p>
  const can = (ids: string[], action: string) =>
    ids.every((id) => data.items.find((i) => i.id === id)?.actions.includes(action))
  const props: Props = { ctx, base, data, go, locate, can, send, busy }
  const status = param('filter')
  const docs = data.items.filter(
    (i) =>
      (!found || found.includes(i.id)) &&
      (back ||
        !['checked', 'pending'].includes(status) ||
        (i.source_check === 'CHECKED') === (status === 'checked')),
  )
  const doc = data.items.find((i) => i.id === selected)
  const list = data.records.filter(
    (r) =>
      r.kind === 'entry' &&
      r.current &&
      r.state !== '已撤销' &&
      (!filterItem || r.items.includes(filterItem)) &&
      (!found || found.includes(r.id)),
  )
  const arrange = data.actions.some((x) => ['edit_split', 'confirm_split'].includes(x))
  const name =
    view === originals
      ? '原始材料'
      : view === entries
        ? '证据目录'
        : view === '事实账本' && axis
          ? '案件时间轴'
          : view
  function dismiss() {
    if (back) setView(back)
    setBack('')
    select('')
    if (!back && param('item')) {
      const url = new URL(location.href)
      url.searchParams.delete('item')
      url.searchParams.set('view', originals)
      history.replaceState(history.state, '', url)
      window.dispatchEvent(new Event('librarychange'))
    }
    const previous = restoreFocus.current
    requestAnimationFrame(() => {
      if (previous?.isConnected) previous.focus()
    })
  }
  const receipt = param('batch') || data.items.find((d) => d.id === focus)?.submission_id
  const ledger = ['事实账本', '来源分组', '冲突核查'].includes(page)
  const analysis = ['证据图谱', '证据挖掘', '要件矩阵', '法律论证', '模拟法庭'].includes(page)
  return (
    <div className={view === parsing ? 'review-library grid gap-2 min-w-0' : 'grid gap-4 min-w-0'}>
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="font-bold mr-auto">{name}</h1>
          {view !== parsing && !analysis && (
            <button
              className={link}
              onClick={() => {
                setMessage('')
                void reload()
              }}
            >
              刷新
            </button>
          )}
          {!ledger && !analysis && (
            <Button
              onClick={() =>
                ctx.open(
                  base + '?tab=证据收件' + (receipt ? '&batch=' + encodeURIComponent(receipt) : ''),
                )
              }
            >
              返回收件
            </Button>
          )}
        </div>
        {ctx.options.document_parsing && !ledger && !analysis && view !== parsing && view !== '本案检索' && (
          <details className="mt-2">
            <summary className={link}>办理指引与进度</summary>
            <p className="text-sm text-muted my-2">原件只读，人工整理不代表事实成立。</p>
            <Guide
              ctx={ctx}
              base={base}
              data={data}
              id={focus}
              view={view}
              choose={(id) => {
                setFocus(id)
                if (view === entries) narrow(id)
              }}
              open={navigate}
              arrange={arrangeFrom}
              intake={(d) =>
                ctx.open(base + '?tab=证据收件' + (d ? '&batch=' + d.submission_id : ''))
              }
              lost={() => clear('材料或权限已更新，请重新载入。')}
            />
          </details>
        )}
        {view === '拆分与归并' && !arrange && <Notice>暂无本案拆分与归并权限。</Notice>}
        {[originals, entries].includes(view) && (
          <div className="mt-4 flex flex-wrap items-center gap-3">
            <input
              className={input + ' min-w-40 flex-1'}
              aria-label="检索本案材料"
              placeholder="检索文件、来源或已标注原文"
              value={query}
              onChange={(e) => filter({ ...predicate, query: e.target.value })}
            />
            <details className="basis-full md:basis-auto open:basis-full">
              <summary className={link}>条件筛选</summary>
              <div className="grid grid-cols-2 gap-3 mt-3 md:grid-cols-4">
                {Object.entries(filters).map(([k, t]) => (
                  <label key={k}>
                    {t}
                    <input
                      className={input}
                      value={predicate[k] || ''}
                      onChange={(e) => filter({ ...predicate, [k]: e.target.value })}
                    />
                  </label>
                ))}
              </div>
              <button className={link + ' mt-2'} onClick={() => filter({})}>
                清空筛选
              </button>
            </details>
          </div>
        )}
      </div>
      {message && (
        <div role="status">
          <Notice tone={message.startsWith('已保存') ? 'green' : 'amber'}>{message}</Notice>
        </div>
      )}
      {ctx.options.retrieval &&
        (page === '本案检索' ||
          (page === parsing &&
            data.items.some((d) =>
              d.actions.some((a) =>
                [
                  'edit_split',
                  'verify_material',
                  'verify_fact',
                  'confirm_split',
                  'confirm_origin',
                  'resolve_conflict',
                ].includes(a),
              ),
            ))) && (
          <div hidden={!!back}>
            <Retrieval
              key={page}
              ctx={ctx}
              root={root}
              review={page === parsing}
              go={go}
              verify={(id, unit) => navigate(parsing, id, false, unit)}
              lost={() => clear('材料或权限已更新，请重新载入。')}
            />
          </div>
        )}
      {page === '要件矩阵' && canReason && data.manager && (
        <div hidden={!!back}>
          <Suspense fallback={<p role="status">正在载入要件矩阵…</p>}>
            <Reasoning {...props} lost={() => clear('要件依据或主办权限已变化，请重新载入。')}
              argue={canArgue ? id => {
                switchTo('法律论证', false, id)
                window.scrollTo(0, 0)
              } : undefined} />
          </Suspense>
        </div>
      )}
      {page === '模拟法庭' && canPractice && data.manager && (
        <div hidden={!!back}>
          <Suspense fallback={<p role="status">正在载入模拟法庭…</p>}>
            <MockCourt {...props} stage={stage}
              lost={() => clear('演练依据或主办权限已变化，请重新载入。')}
              move={step => {
                switchTo('模拟法庭', false, '', step)
                window.scrollTo(0, 0)
              }} />
          </Suspense>
        </div>
      )}
      {page === '法律论证' && canArgue && data.manager && (
        <div hidden={!!back}>
          <Suspense fallback={<p role="status">正在载入法律论证…</p>}>
            <Arguments {...props} initialRow={param('element')}
              lost={() => clear('论证依据或主办权限已变化，请重新载入。')}
              matrix={id => {
                switchTo('要件矩阵', false, id)
                window.scrollTo(0, 0)
              }} />
          </Suspense>
        </div>
      )}
      {page === '证据图谱' && ctx.options.retrieval && (
        <div hidden={!!back}>
          <EvidenceGraph {...props} lost={() => clear('图谱依据或访问权限已变化，请重新载入。')} />
        </div>
      )}
      {page === '证据挖掘' && canMine && data.manager && (
        <div hidden={!!back}>
          <Suspense fallback={<p role="status">正在加载证据挖掘…</p>}>
            <EvidenceMining {...props} lost={() => clear('挖掘权限或依据已变化，请重新载入。')}
              openFact={id => {
                switchTo('事实账本')
                setTargetFact(id)
              }}
              arrange={() => switchTo('拆分与归并')} />
          </Suspense>
        </div>
      )}
      {ledger && (
        <div hidden={!!back}>
          <Ledger {...props} section={page} basis={basis} targetFact={targetFact}
            lost={() => clear('核查依据或访问权限已变化，请重新载入。')}
            openFacts={() => switchTo('事实账本')} />
        </div>
      )}
      {view === parsing && (
        <Parsing
          key={parseNav}
          arrange={arrangeFrom}
          focusItem={setFocus}
          ctx={ctx}
          base={base}
          docs={data.items}
          initialItem={param('item')}
          preview={param('parse') === 'preview'}
          lost={() => clear('材料或权限已更新，请重新载入。')}
        />
      )}
      {arrange && view !== parsing && (
        <div hidden={view !== '拆分与归并'}>
          <Drafts
            {...props}
            key={draftEpoch}
            focus={focus}
            reload={reload}
            lost={() => clear('材料或权限已更新，请重新载入。')}
            seed={seed}
            done={(item) => {
              setSeed(undefined)
              navigate(entries, item)
              setFullEntries(true)
            }}
          />
        </div>
      )}
      {page === entries && (
        <div hidden={!!back}>
          <Section
            title={'正式条目 · ' + list.length}
            sub="仅显示获准范围内的证据。"
            action={
              list.length > 0 && (
                <Button onClick={() => setFullEntries(!fullEntries)}>
                  {fullEntries ? '返回目录表格' : '展开全部原文'}
                </Button>
              )
            }
          >
            {filterItem && (
              <button className={link} onClick={() => narrow('')}>
                显示全部条目
              </button>
            )}
            <Entries
              {...props}
              list={list}
              detailed={fullEntries}
              propose={(ref) => {
                setBasis(ref)
                switchTo('事实账本')
              }}
            />
            {!list.length && (
              <div className="p-6 text-center text-muted">
                暂无符合条件的证据条目。
                <button className={link} onClick={() => switchTo(originals)}>
                  查看原始文件
                </button>
              </div>
            )}
          </Section>
        </div>
      )}
      {view === originals && (
        <>
          <Section title={'原始文件 · ' + docs.length} sub="未标注的文件只匹配已登记的信息。">
            {!back && ['checked', 'pending'].includes(status) && (
              <Button onClick={() => switchTo(originals)}>
                {status === 'checked' ? '收件来源已核' : '收件来源待核'} · 清除筛选
              </Button>
            )}
            <div className="original-columns hidden md:grid text-xs text-muted bg-paper px-3 py-2">
              <span>文件名称</span>
              <span>提供人</span>
              <span>接收日期与密级</span>
              <span>收件状态</span>
            </div>
            <div className="divide-y divide-line original-list">
              {docs.map((i) => (
                <button
                  key={i.id}
                  className={
                    'original-columns flex w-full items-center flex-wrap gap-3 p-3 text-left rounded-lg ' +
                    (i === doc ? 'bg-canvas' : 'hover:bg-paper')
                  }
                  onClick={() => go(i.id)}
                >
                  <span className="font-semibold flex-1 min-w-36 break-all text-teal">
                    {i.original_name}
                  </span>
                  <span>{i.provider_name || i.provider_org || '来源待核'}</span>
                  <span className="text-muted text-xs">
                    {i.received_at.slice(0, 10)} · {i.sensitivity}
                  </span>
                  <Badge tone={i.source_check === 'CHECKED' ? 'green' : 'amber'}>
                    {i.source_check === 'CHECKED' ? '收件已核对' : '待主办核对'}
                  </Badge>
                  ›
                </button>
              ))}
            </div>
            {!docs.length && (
              <p className="text-muted">
                暂无匹配且可查看的原件。请检查收件状态、查看权限或筛选条件。
              </p>
            )}
          </Section>
          {doc && (
            <div
              id="original"
              tabIndex={-1}
              className="original-drawer"
              role="region"
              aria-label="原件详情"
              onKeyDown={(e) => {
                if (e.key === 'Escape' && !e.defaultPrevented) dismiss()
              }}
            >
              <div className="drawer-bar">
                <b className="break-all">{doc.original_name}</b>
                {ctx.options.document_parsing && (
                  <Button onClick={() => navigate(parsing, doc.id)}>打开阅卷</Button>
                )}
                <Button onClick={dismiss}>{back ? '返回' + back : '关闭详情'}</Button>
              </div>
              {message && <Notice>{message}</Notice>}
              <div className="grid items-start min-w-0 gap-4 xl:grid-cols-[1.35fr_1fr]">
                <Section title="原件预览" sub={doc.submission_no + ' · ' + doc.receipt_no}>
                  {inPage(doc.original_name) ? (
                    <Preview
                      key={doc.id}
                      doc={doc}
                      base={base}
                      signal={ctx.signal}
                      area={area}
                      change={setArea}
                      editable={can([doc.id], 'edit_split') && doc.source_check === 'CHECKED'}
                      lost={() => clear('原件访问已失效。')}
                    />
                  ) : (
                    <ParsedSource
                      doc={doc}
                      base={base}
                      ctx={ctx}
                      location={position.location}
                      quote={position.quote}
                      lost={() => clear('原件访问已失效。')}
                    />
                  )}
                </Section>
                <Annotations key={doc.id} {...props} doc={doc} area={area} />
              </div>
            </div>
          )}
        </>
      )}
    </div>
  )
}
function Annotations({
  data,
  doc,
  base,
  ctx,
  go,
  send,
  busy,
  area,
}: Props & { doc: Doc; area: Area }) {
  const edit = doc.actions.includes('edit_split')
  const review = doc.actions.includes('verify_material')
  const [samples, setSamples] = useState<Mark[]>([])
  const [quote, setQuote] = useState('')
  const [quality, setQuality] = useState('清晰')
  const [source, setSource] = useState('MANUAL')
  const [warning, setWarning] = useState('')
  const path = 'items/' + doc.id
  const file_version_id = doc.file_version_id
  const units = data.records.filter((r) => r.kind === 'unit' && r.items[0] === doc.id)
  const copies = data.items.filter((other) => other.id !== doc.id && other.sha256 === doc.sha256)
  const related = (id: string) => {
    const refs = new Set(
      data.records
        .filter((r) => r.kind === 'entry')
        .flatMap((r) => r.parts.filter((p) => p.unit_id === id).map((p) => p.id)),
    )
    const props = new Set(
      data.records.filter((r) => r.kind === 'use' && refs.has(r.ref)).map((r) => r.prop),
    )
    return data.records.filter((r) => r.kind === 'proposition' && props.has(r.id))
  }
  const accepted =
    data.records.find(
      (r) => r.kind === 'material' && r.current && !r.impact && r.items[0] === doc.id,
    )?.units || []
  useEffect(() => {
    if (!edit || !inPage(doc.original_name)) return
    api<{ samples: Mark[] }>(base + '/organization/' + path, { signal: ctx.signal })
      .then((d) => setSamples(d.samples))
      .catch(() => setWarning('样例加载失败，请重新载入。'))
  }, [doc.id, edit])
  return (
    <Section
      title="原文与核验"
      sub={
        '来源 ' +
        (doc.provider_name || doc.provider_org || '未知') +
        ' · 已标注 ' +
        units.length +
        ' 段 · 纳入 ' +
        accepted.length +
        ' 段'
      }
    >
      <p className="text-muted text-sm mb-3">
        接收时间 {new Date(doc.received_at).toLocaleString('zh-CN')} · 回执 {doc.receipt_no}
      </p>
      {copies.length > 0 && (
        <Notice>
          可见材料中另有 {copies.length} 份文件与此原件的 SHA-256
          相同。请分别核对交付记录和信息出处。
          {copies.map((d) => (
            <button key={d.id} className={link + ' ml-2'} onClick={() => go(d.id)}>
              查看回执 {d.receipt_no} 的原件
            </button>
          ))}
        </Notice>
      )}
      {warning && <Notice>{warning}</Notice>}
      {doc.source_check !== 'CHECKED' ? (
        <Notice>来源尚未核对通过，请主办律师在收件回执逐件核对。</Notice>
      ) : (
        edit &&
        inPage(doc.original_name) && (
          <form
            className="grid gap-3 mb-4"
            onSubmit={async (e) => {
              e.preventDefault()
              const f = e.currentTarget,
                values = Object.fromEntries(new FormData(f))
              const id = await send(
                path + '/units',
                {
                  ...values,
                  order: Number(values.order || 0),
                  overlap: !!values.overlap,
                  file_version_id,
                  ...area,
                  quote,
                  quality,
                  source,
                },
                doc.revision,
              )
              if (id) {
                setQuote('')
                setSource('MANUAL')
                setQuality('清晰')
                f.reset()
              }
            }}
          >
            {samples.length > 0 && (
              <div className="flex flex-wrap gap-3">
                {samples.map((s, n) => (
                  <button
                    key={n}
                    type="button"
                    className={link}
                    onClick={() => {
                      go(doc.id, s)
                      setQuote(s.quote)
                      setQuality(s.quality)
                      setSource('FIXTURE')
                    }}
                  >
                    标注样例 · 第 {s.page} 页
                  </button>
                ))}
              </div>
            )}
            <label>
              {source === 'FIXTURE' ? '标注样例' : '人工录入'} · 第 {area.page} 页
              <textarea
                className={input}
                required
                placeholder="按框选范围抄录原文，保留原话"
                aria-label="原文摘录"
                value={quote}
                onChange={(e) => {
                  setSource('MANUAL')
                  setQuote(e.target.value)
                }}
              />
            </label>
            <div className="flex gap-3">
              <label className="flex-1">
                质量
                <select
                  className={input}
                  value={quality}
                  onChange={(e) => {
                    setSource('MANUAL')
                    setQuality(e.target.value)
                  }}
                >
                  {['清晰', '低清', '缺页', '断档', '待核'].map((q) => (
                    <option key={q}>{q}</option>
                  ))}
                </select>
              </label>
              <label className="flex-1">
                消息序号
                <input className={input} name="order" type="number" min={0} placeholder="选填" />
              </label>
            </div>
            <input className={input} placeholder="上下文或形成说明" name="context" />
            <input className={input} placeholder="缺失片段、附件或待补原因" name="gap" />
            <label>
              <input type="checkbox" name="overlap" /> 标记为重叠或相似内容
            </label>
            <Button type="submit" disabled={busy || !quote.trim()} tone="primary">
              保存标注
            </Button>
          </form>
        )
      )}
      <div className="grid gap-3">
        {units.map((u) => (
          <article key={u.id} className={card}>
            <div className="flex gap-2 flex-wrap">
              <Badge tone={accepted.includes(u.id) ? 'green' : 'amber'}>
                {u.impact ||
                  (!u.current ? '历史版本' : accepted.includes(u.id) ? '已纳入' : '待审核')}
              </Badge>
              <Badge>
                {sourceName(u.source)} · {u.quality}
              </Badge>
              <button className={link} onClick={() => go(doc.id, u)}>
                定位{markLabel(u)}
              </button>
            </div>
            <p className="whitespace-pre-wrap font-medium">{u.quote}</p>
            <small>
              {stamp(u)} {u.order ? '消息 ' + u.order : ''} {u.overlap ? '重叠待核' : ''}{' '}
              {u.context} {u.gap}
            </small>
            {data.records
              .filter((r) => r.unit_id === u.id)
              .map((r) => (
                <p key={r.id} className="text-xs text-muted">
                  {r.field} · {r.state} {r.value}　{r.reason}　{stamp(r)}
                </p>
              ))}
            {data.records
              .filter((r) => r.kind === 'entry' && r.deps.includes(u.id))
              .map((r) => (
                <p key={r.id}>
                  关联条目 · {r.title} {r.current ? '' : '（历史）'}
                </p>
              ))}
            {related(u.id).map((r) => (
              <p key={r.id}>关联命题 · {r.question}</p>
            ))}
            {u.source === 'AUTO' && u.quality === '待核' && (
              <p className="text-muted">请先在「解析与复核」中对照原件。</p>
            )}
            {u.current &&
              !u.impact &&
              !(u.source === 'AUTO' && u.quality === '待核') &&
              doc.source_check === 'CHECKED' &&
              (edit || review) && (
                <details>
                  <summary className={link}>{review ? '核验与纳入' : '建议更正'}</summary>
                  <form
                    className="mt-3 grid gap-2"
                    onSubmit={async (e) => {
                      e.preventDefault()
                      const f = e.currentTarget
                      if (
                        await send(
                          path + '/reviews',
                          {
                            file_version_id,
                            unit_id: u.id,
                            ...Object.fromEntries(new FormData(f)),
                          },
                          doc.revision,
                        )
                      )
                        f.reset()
                    }}
                  >
                    <select className={input} aria-label="核验字段" name="field">
                      {['原文', '金额', '案由', '身份', '归属', '质量'].map((x) => (
                        <option key={x}>{x}</option>
                      ))}
                    </select>
                    <input className={input} name="value" placeholder="建议值或修订原文" />
                    <select className={input} aria-label="处理决定" name="decision">
                      {[
                        ...(review ? ['纳入', '暂缓', '待补', '退回', '采纳'] : []),
                        ...(edit ? ['建议'] : []),
                      ].map((x) => (
                        <option key={x}>{x}</option>
                      ))}
                    </select>
                    <input
                      required
                      className={input}
                      name="reason"
                      aria-label="核验依据"
                      placeholder="说明归属、关键字段或处理依据"
                    />
                    <Button disabled={busy} type="submit">
                      记录决定
                    </Button>
                  </form>
                </details>
              )}
          </article>
        ))}
      </div>
    </Section>
  )
}
