import { ParsingSettings } from './ParsingSettings'
import { useEffect, useRef, useState } from 'react'
import { hasIntakeGrant, type Details, type Context } from './case-api'
import { Brand } from './ui'
import { courtStage, courtStages } from './court'

const paths = {
  court: 'M12 3v17M7 21h10M3 7l9-2 9 2M5 7l-3 7q3 4 6 0L5 7M2 14h6M19 7l-3 7q3 4 6 0l-3-7M16 14h6',
  arrow: 'M9 6l6 6-6 6',
  pin: 'M8 3h8l-1 8 4 4H5l4-4zM12 15v7',
  home: 'M3 10 12 3l9 7v10H3z M9 20v-7h6v7',
  cases: 'M2 7h20v13H2z M8 7V4h8v3 M2 12q10 4 20 0 M12 12v4',
  tasks: 'M8 5H5v16h14V5h-3 M8 3h8v4H8z M8 14l3 3 5-6',
  usage: 'M3 3v18h18 M8 16v-5 M13 16V5 M18 16V9',
  trash: 'M3 6h18 M9 6V3h6v3 M5 6l1 15h12l1-15 M10 10v7 M14 10v7',
  panel: 'M3 4h18v16H3z M9 4v16',
  overview: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  info: 'M5 2h10l4 4v16H5z M14 2v6h5 M9 12h6M9 16h5',
  upload: 'M4 15v5h16v-5 M12 16V3 M7 8l5-5 5 5',
  library: 'M2 5h8l2 3h10v12H2z M2 11h20',
  directory: 'M4 5h1m4 0h11M4 12h1m4 0h11M4 19h1m4 0h11',
  facts: 'M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14',
  timeline: 'M6 3v6m0 6v6 M3 12a3 3 0 1 1 6 0 3 3 0 0 1-6 0 M12 5h8M12 12h6M12 19h8',
  issue: 'M12 3 2 21h20z M12 10v4m0 3v.3',
  team: 'M3 21v-2a6 6 0 0 1 12 0v2 M5 7a4 4 0 1 1 8 0 4 4 0 1 1-8 0 M17 4a4 4 0 0 1 0 7m1 3q4 1 4 6',
  history: 'M3 5v5h5 M3 10a9 9 0 1 1 1 7 M12 7v6l4 2',
  back: 'M4 12h16 M10 6l-6 6 6 6',
  add: 'M5 12h14 M12 5v14',
  logout: 'M11 4H4v16h7 M10 12h11 M17 8l4 4-4 4',
  search: 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0 M15 15l6 6',
  graph: 'M5 12l13-7M5 12l13 7M7 12a2 2 0 1 1-4 0 2 2 0 1 1 4 0M20 5a2 2 0 1 1-4 0 2 2 0 1 1 4 0M20 19a2 2 0 1 1-4 0 2 2 0 1 1 4 0',
}
export type IconName = keyof typeof paths
export function Icon({ name }: { name: IconName }) {
  return (
    <svg
      width="19"
      height="19"
      viewBox="0 0 24 24"
      aria-hidden="true"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d={paths[name]} />
    </svg>
  )
}

type Props = { ctx: Context; detail?: Details; logout: () => void; back: () => void }
type Destination = [IconName, string, string]
export function Navigation({ ctx, detail, logout, back }: Props) {
  const { user, options, open } = ctx
  const nav = useRef<HTMLElement>(null)
  const [manual, setCompact] = useState(() => localStorage.getItem('caseaxis:compact') === '1')
  const [search, setSearch] = useState(location.search)
  const params = new URLSearchParams(search)
  const view = params.get('view')
  const c = detail?.item
  const base = '/cases/' + c?.id
  const tab = (name: string) => base + '?tab=' + name
  const library = tab('证据材料库')
  const hasLibrary = options.evidence_intake && options.evidence_organization && detail?.library
  const manager = !!c?.actions.includes('manage')
  const [canArrange, setArrange] = useState(false)
  useEffect(() => {
    if (manager || !hasLibrary) return
    const controller = new AbortController()
    hasIntakeGrant(base, controller.signal, ['edit_split', 'confirm_split'])
      .then((ok) => {
        if (!controller.signal.aborted) setArrange(ok)
      })
      .catch(() => {})
    return () => controller.abort()
  }, [base, manager, hasLibrary])
  const groups: [string, Destination[]][] = []
  let current: string
  if (detail) {
    groups.push(['案件资料', [['info', '案件基本信息', tab('案件信息')]]])
    const evidence: Destination[] = []
    if (options.evidence_intake) evidence.push(['upload', '证据收件', tab('证据收件')])
    if (hasLibrary) {
      evidence.push(['library', '原始材料', library + '&view=原始文件'])
      if (options.retrieval) evidence.push(['library', '本案检索', library + '&view=本案检索'])
      if (options.retrieval) evidence.push(['graph', '证据图谱', library + '&view=证据图谱'])
      if (manager && options.evidence_mining)
        evidence.push(['search', '证据挖掘', library + '&view=证据挖掘'])
      if (options.document_parsing)
        evidence.push(['info', '解析与复核', library + '&view=解析与复核'])
      if (manager || canArrange)
        evidence.push(['tasks', '拆分与归并', library + '&view=拆分与归并'])
      evidence.push(['directory', '证据目录', library + '&view=证据条目'])
    }
    if (evidence.length) groups.push(['证据管理', evidence])
    if (hasLibrary)
      groups.push([
        '事实梳理',
        [
          ['facts', '事实账本', library + '&view=事实账本'],
          ['timeline', '案件时间轴', library + '&view=事实账本&mode=timeline'],
          ['library', '来源分组', library + '&view=来源分组'],
          ['issue', '冲突核查', library + '&view=冲突核查'],
        ],
      ])
    if (manager && (options.agent_lab || import.meta.env.VITE_AGENT_PORTAL)) {
      groups.push(['智能体演练', [['search', '智能体运行', tab('智能体运行')]]])
    }
    if (manager && hasLibrary && c?.status === '办理中') {
      groups.push(['模拟法庭', courtStages.map(stage =>
        ['court', stage, library + '&view=模拟法庭&stage=' + stage] as Destination)])
    }
    if (manager) {
      const law: Destination[] = []
      if (options.legal_research) law.push(['search', '法律检索', tab('法律检索')])
      if (hasLibrary && options.case_reasoning)
        law.push(['overview', '要件矩阵', library + '&view=要件矩阵'])
      if (hasLibrary && c?.status === '办理中' && options.case_arguments)
        law.push(['info', '法律论证', library + '&view=法律论证'])
      if (law.length) groups.push(['法律研究', law])
    }
    groups.push([
      '协作与管理',
      [
        ['team', '团队与权限', tab('团队与权限')],
        ...(options.evidence_intake
          ? [['tasks', '补证与核查任务', tab('证据收件') + '&tasks=open'] as Destination]
          : []),
        ['history', '操作记录', tab('操作记录')],
        ['usage', '成本与用量', base + '?view=usage'],
      ],
    ])
    current = view === 'usage' ? '成本与用量' : detail.tab
    if (current === '案件信息') current = '案件基本信息'
    if (current === '证据收件' && params.get('tasks') === 'open') current = '补证与核查任务'
    if (current === '证据材料库') {
      const last = localStorage.getItem(['caseaxis-library', user.membership_id, c!.id].join('/'))
      current =
        params.get('parse') && options.document_parsing
          ? '解析与复核'
          : view === '原始文件' ||
              (!view &&
                (params.get('item') ||
                  last === '原始文件' ||
                  (!last && c?.case_role === 'assistant')))
            ? '原始材料'
            : view || '证据目录'
      if (view === '证据条目') current = '证据目录'
      if (view === '事实账本')
        current = params.get('mode') === 'timeline' ? '案件时间轴' : '事实账本'
      if (view === '冲突核查') current = view
      if (view === '模拟法庭') current = courtStage(params.get('stage'))
    }
  } else {
    const personal: Destination[] = [
      ['home', '工作首页', '/cases'],
      ['cases', '我的案件', '/cases?view=list'],
    ]
    if (options.evidence_intake) personal.push(['tasks', '办案任务', '/cases?view=tasks'])
    const more: Destination[] = [['usage', '成本与用量', '/cases?view=usage']]
    if (options.pack_admin) more.push(['directory', '规则包管理', '/cases?view=rule-packs'])
    if (options.can_create) more.push(['trash', '回收站', '/cases?view=trash'])
    groups.push(['工作空间', personal], ['管理', more])
    current =
      groups.flatMap(([, items]) => items).find(([, , url]) => url === '/cases' + search)?.[1] ??
      '工作首页'
  }
  const activeGroup =
    groups.find(([, items]) => items.some(([, label]) => label === current))?.[0] || ''
  const reading = current === '解析与复核'
  const [wide, setWide] = useState(false)
  const [desktop, setDesktop] = useState(() => window.matchMedia('(min-width: 901px)').matches)
  useEffect(() => {
    const width = window.matchMedia('(min-width: 901px)')
    const update = () => setDesktop(width.matches)
    width.addEventListener('change', update)
    return () => width.removeEventListener('change', update)
  }, [])
  const compact = desktop && (reading ? !wide : manual)
  const [expanded, setExpanded] = useState(activeGroup)
  const pinKey = 'caseaxis:pinned:' + user.membership_id
  const [pins, setPins] = useState(
    () => new Set((localStorage.getItem(pinKey) || '').split('|').filter(Boolean)),
  )
  function togglePin(name: string) {
    const next = new Set(pins)
    if (next.has(name)) next.delete(name)
    else next.add(name)
    localStorage.setItem(pinKey, [...next].join('|'))
    setPins(next)
  }
  useEffect(() => {
    setExpanded(activeGroup)
    setWide(false)
  }, [current, activeGroup])
  function navigate(path: string) {
    if (detail?.tab === '证据材料库' && path.startsWith(library)) {
      // 首屏尚在取数时也保留回执，避免快速切页后丢失原收件批次。
      const receipt = new URLSearchParams(location.search).get('batch')
      if (receipt) path += '&batch=' + encodeURIComponent(receipt)
      const event = new CustomEvent('librarynavigate', { detail: path, cancelable: true })
      if (!window.dispatchEvent(event)) return
    }
    open(path)
  }
  useEffect(() => {
    const update = () => setSearch(location.search)
    window.addEventListener('librarychange', update)
    return () => window.removeEventListener('librarychange', update)
  }, [])
  useEffect(() => {
    const area = nav.current
    const active = area?.querySelector<HTMLElement>('[aria-current="page"]')
    if (!area || !active) return
    const box = active.getBoundingClientRect(),
      frame = area.getBoundingClientRect()
    if (box.bottom > frame.bottom || box.top < frame.top)
      area.scrollTop += box.top - frame.top - frame.height / 2
    if (box.right > frame.right || box.left < frame.left)
      area.scrollLeft += box.left - frame.left - frame.width / 2
  }, [current, compact, expanded])
  const home = () => open('/cases')
  return (
    <>
      <aside className={'rail' + (c ? ' case-rail' : '') + (compact ? ' compact' : '')}>
        <button
          className="rail-brand"
          aria-label={c ? '我的案件' : '案轴首页'}
          title={c ? '我的案件' : '工作首页'}
          onClick={c ? () => open('/cases?view=list') : home}
        >
          <Brand />
        </button>
        <nav ref={nav} aria-label="主导航">
          {c && (
            <button className="rail-return" title="返回我的案件" onClick={back}>
              <Icon name="back" />
              <span>← 返回我的案件</span>
            </button>
          )}
          {c && (
            <div className="rail-group">
              <div className="rail-case">
                <strong title={c.title}>{c.title}</strong>
                <small>{c.case_no}</small>
              </div>
              <button
                title="案件概览"
                aria-current={current === '案件概览' ? 'page' : undefined}
                onClick={() => open(base)}
              >
                <Icon name="overview" />
                <span>案件概览</span>
              </button>
            </div>
          )}
          {groups.map(([name, items]) => {
            const pinned = pins.has(name)
            const shown = expanded === name || pinned
            return (
              <div key={name} className="rail-group">
                {c ? (
                  <button
                    className={'tree-title' + (activeGroup === name ? ' active' : '')}
                    title={name}
                    aria-expanded={shown && !compact}
                    onClick={() => {
                      if (compact) {
                        if (reading) setWide(true)
                        else setCompact(false)
                        setExpanded(name)
                      } else {
                        if (pinned) togglePin(name)
                        setExpanded(shown ? '' : name)
                      }
                    }}
                  >
                    <Icon name={items[0][0]} />
                    <span>{name}</span>
                    <span className="ml-auto">
                      <Icon name="arrow" />
                    </span>
                  </button>
                ) : (
                  <div className="rail-caption">{name}</div>
                )}
                {(!c || shown) && (
                  <div className={c ? 'tree-items' : 'contents'}>
                    {items.map(([icon, label, path]) => {
                      const attrs = {
                        'aria-current': current === label ? ('page' as const) : undefined,
                        title: label,
                      }
                      const child = (
                        <>
                          <Icon name={icon} />
                          <span>{label}</span>
                        </>
                      )
                      return ['facts', 'issue', 'timeline', 'directory'].includes(icon) ||
                        icon === 'trash' ? (
                        <a
                          key={label}
                          {...attrs}
                          href={path}
                          onClick={(e) => {
                            if (!e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey) {
                              e.preventDefault()
                              navigate(path)
                            }
                          }}
                        >
                          {child}
                        </a>
                      ) : (
                        <button key={label} {...attrs} onClick={() => navigate(path)}>
                          {child}
                        </button>
                      )
                    })}
                    {c && (
                      <button
                        className="pin-group"
                        aria-pressed={pinned}
                        onClick={() => togglePin(name)}
                      >
                        <Icon name="pin" />
                        <span>{pinned ? '取消固定' : '固定此组'}</span>
                      </button>
                    )}
                  </div>
                )}
              </div>
            )
          })}
        </nav>
        <div className="rail-firm" title={user.firm_name}>
          <Icon name="cases" />
          <span>{user.firm_name}</span>
        </div>
      </aside>
      <header className="desk-bar">
        <button
          className="rail-toggle"
          title={compact ? '展开导航' : '收起导航'}
          aria-label={compact ? '展开导航' : '收起导航'}
          aria-expanded={!compact}
          onClick={() => {
            if (reading) {
              setWide(!wide)
              return
            }
            localStorage.setItem('caseaxis:compact', compact ? '0' : '1')
            setCompact(!compact)
          }}
        >
          <Icon name="panel" />
        </button>
        {c ? (
          <div className="desk-identity">
            <strong className="case-marker" title={c.title}>
              {c.title}
            </strong>
            {activeGroup && <small>{activeGroup}　/</small>}
            <strong>{current}</strong>
          </div>
        ) : (
          <div className="desk-identity">
            <strong>{user.firm_name}</strong>
          </div>
        )}
        <ParsingSettings id={user.membership_id} />
        <div className="desk-person">
          <b aria-hidden="true">{user.display_name[0]}</b>
          <span>{user.display_name}</span>
          <small>{user.role}</small>
        </div>
        <button className="desk-logout" onClick={logout} title="退出登录" aria-label="退出登录">
          <Icon name="logout" />
          <span>退出登录</span>
        </button>
      </header>
    </>
  )
}
