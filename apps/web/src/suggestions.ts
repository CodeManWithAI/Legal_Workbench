import type { Data, Doc, Part, Row } from './organize'

// 只对已经核定的条目原话给建议。主体、发言人、事件时间与记录时间不能互填。
type Term = { kind: string; value: string; role?: string }
type Extract = Row & {
  file_version_id?: string
  candidates?: Term[]
  checks?: { recorded_time?: string }
}

function candidates(part: Part, data: Data) {
  const version = data.records.find((row) => row.id === part.unit_id && row.kind === 'unit')
  if (
    !version?.current ||
    version.impact ||
    !version.items?.includes(part.item_id) ||
    version.quote !== part.quote ||
    (version as Extract).file_version_id !== part.file_version_id
  ) {
    return { terms: [] as Term[], recorded: undefined }
  }
  const original = data.records.find((row) => row.id === version.previous && row.kind === 'unit')
  const source = [version, original].find(
    (row) =>
      row &&
      !row.impact &&
      (row as Extract).file_version_id === part.file_version_id &&
      row.items?.includes(part.item_id) &&
      row.quote === part.quote &&
      Array.isArray((row as Extract).candidates),
  ) as Extract | undefined
  const terms =
    source?.candidates?.filter(
      (c) => typeof c.value === 'string' && !!c.value && part.quote.includes(c.value),
    ) || []
  return { terms, recorded: source?.checks?.recorded_time }
}

const reported = (s: string) =>
  /转述|(?<!证)据(?:说|.{1,12}称)|听说|告诉我|听.{1,8}说|[他她]说/.test(s)
const conditional = (s: string) => /只要|如果|若(?!干)|合格后|等到|通过后|满足条件/.test(s)
const negative = (s: string) =>
  /没有|尚未|并未|从未|[没未]支付|没[还付收转给]|否认|未[付收还转]|没说|不欠|不承认|无需/.test(s)
const future = (s: string) =>
  /承诺|下个?[月周]|明天|周[一二三四五六日]前|即将|保证|会还|一定/.test(s)
const planned = (s: string) => /约定|应付|应当|应于|预计|计划|将于|将支付|拟支付/.test(s)
const promised = (s: string) => planned(s) || future(s)
const eventPattern = /(?:\d{4}年\d{1,2}月\d{1,2}日|上个?月|下个?月|上周|下周|昨[天日]|今天|明天)/
const subjectPattern =
  /(?:付款人|出借人|借款人|收款人|甲方|乙方)[：:\s]*([\u3400-\u9fff]{2,24})(?=[、，,。；;\s]|$)/

// 角色后的整段可能是谓语。提取候选和回退匹配都要检查，不能把行为当作人名。
function possibleName(value: string) {
  if (/(?:公司|合作社|事务所|分行|支行)$/.test(value)) return true
  return (
    !negative(value) &&
    !promised(value) &&
    !conditional(value) &&
    !/已[经收付转]|另行|转账|支付|付款|收款|还款|收到|交付|归还|同意|拒绝|人民币|^应[向在]/.test(
      value,
    )
  )
}

export function describe(text: string) {
  const payment =
    /支付|转账|转款|还款|付清|给你|还钱|还了|打款|归还|还没转|没转|交付|还[。！？，]|付款(?!人)|到账|实付|应付/.test(
      text,
    )
  let label = '材料内容'
  let question = '这段记载的事项能否得到其他材料印证？'
  let direction = '待核'
  if (/没(?:有)?说|从未表示|没(?:有)?讲过/.test(text)) {
    label = '否认曾作陈述'
    question = '是否曾作出所指陈述？'
  } else if (reported(text)) {
    label = '转述'
    question = '所转述的说法能否从原始来源得到核实？'
  } else if (conditional(text) && payment) {
    label = '附条件安排'
    question = '约定的付款条件是否已满足？'
  } else if (/不是不还|并非不还|愿意还/.test(text)) {
    label = '还款意愿'
    question = '是否曾表达还款意愿？'
  } else if (negative(text)) {
    label = '否定表述'
    if (payment || /收[到款]/.test(text)) {
      question = /收[到款]|到账/.test(text) ? '所述款项是否已到账？' : '是否实际履行了付款义务？'
      direction = '反向'
    }
  } else if (payment && planned(text) && /实付|实际支付|已支付|已付款|已到账/.test(text)) {
    label = '约定与履行线索'
    question = '约定付款与实际支付分别有哪些凭证？'
  } else if (payment && planned(text) && !/承诺|保证/.test(text)) {
    label = '付款安排线索'
    question = '原文记载了怎样的付款安排和期限？'
  } else if (payment && future(text)) {
    label = '付款承诺线索'
    question = '是否曾作出付款承诺？'
    direction = '正向'
  } else if (payment) {
    label = '付款陈述'
    question = '是否实际履行了付款义务？'
  } else if (/借款|出借/.test(text)) {
    question = '双方是否存在借款约定及实际交付？'
  }
  const purpose = '核对' + label + '「' + text.slice(0, 110) + (text.length > 110 ? '…' : '') + '」'
  return { label, question, purpose, direction }
}

export function interpret(part: Part, data: Data) {
  const text = part.quote
  const { terms, recorded } = candidates(part, data)
  const fallback = text.match(subjectPattern)?.[1]
  const subject =
    terms.find((c) => (c.kind === 'PERSON' || c.kind === 'ORG') && possibleName(c.value))?.value ||
    (fallback && possibleName(fallback) ? fallback : undefined)
  const time = terms.find(
    (c) => ['DATE', 'RELATIVE_DATE'].includes(c.kind) && c.role !== 'recorded',
  )
  const event =
    time?.value ||
    (!/记录时间|打印日期|录入时间|制单时间/.test(text) ? text.match(eventPattern)?.[0] : undefined)
  return {
    ...describe(text),
    subject,
    event,
    recorded,
    speaker: part.location?.speaker,
  }
}

export type HintItem = {
  ids: string[]
  message: string
  kind: '陈述' | '金额' | '时间' | '主体' | '材料来源' | '信息来源'
  dimension?: 'MATERIAL' | 'INFORMATION'
  relation?: string
  path?: string
  missing?: string
}

type Evidence = { use: Row; part: Part; doc: Doc }

const normalize = (s: string) => s.replace(/[\s“”「」。，、！：]/g, '')
const quotation = (s: string) => normalize(s.replace(/^.{1,16}?(?:转述|告诉我|说|称)[：:\s]*/, ''))

function origins(a: Evidence, b: Evidence, ids: string[]): HintItem[] {
  const result: HintItem[] = []
  const x = a.use.quote,
    y = b.use.quote
  const la = a.part.location,
    lb = b.part.location
  const sameFile = a.doc.sha256 && a.doc.sha256 === b.doc.sha256
  const sameMessage =
    !!la?.message_id &&
    la.message_id === lb?.message_id &&
    !!(
      'conversation' in la &&
      'conversation' in lb &&
      la.conversation &&
      la.conversation === lb.conversation
    )
  const audio = (la?.type === 'audio') !== (lb?.type === 'audio')
  const copied = normalize(x).length >= 4 && normalize(x) === normalize(y)
  const transcript = audio && copied
  const common = quotation(x)
  const retold = (reported(x) || reported(y)) && common.length >= 4 && common === quotation(y)
  if (sameFile || sameMessage || transcript || (copied && (a.part.overlap || b.part.overlap))) {
    const message = sameFile
      ? '同一文件内容，核对形成和复制关系。'
      : sameMessage
        ? '会话与消息编号相同，核对原始消息。'
        : transcript
          ? '录音与文字表述相同，核对是否为该录音的转写。'
          : '原文重合，有人工标记，核对截取和复制关系。'
    result.push({
      ids,
      kind: '材料来源',
      dimension: 'MATERIAL',
      message,
      relation: transcript ? '转换' : '未知',
      path: (a.doc.original_name + ' ↔ ' + b.doc.original_name).slice(0, 500),
      missing: '待核原始载体、复制过程和先后顺序',
    })
  }
  if (sameMessage || copied || retold) {
    result.push({
      ids,
      kind: '信息来源',
      dimension: 'INFORMATION',
      message: retold
        ? '可能转述同一说法，核对最初陈述人。'
        : sameMessage
          ? '两处指向同一消息编号，核对最初消息与传播过程。'
          : '两处原话相同，尚不能确定是否独立得知。',
      relation: retold ? '转述' : '未知',
      path: retold ? '最初陈述 → 后续转述（路径待核）' : '两处记录的传播路径待核',
      missing: '待核最初陈述人、获取时间与传播环节',
    })
  }
  return result
}

// 只比较单一、完整的人民币金额，以分计算。多个候选、混合币种、负数或疑似截断均交人工核查。
function amount(s: string) {
  if (
    /美元|港元|港币|欧元|日元|外币|人民币以外|USD|HKD|EUR|JPY|[$€]|[壹贰叁肆伍陆柒捌玖拾佰仟]|(?:负|[+＋－−-])\s*\d[\d.,，]*\s*[万亿]?\s*元/i.test(
      s,
    )
  )
    return
  const hits = [
    ...s.matchAll(
      /(?<![\d.+\-])(?<!\d[,，])(\d{1,3}(?:[,，]\d{3})+|\d{1,12})(?:\.(\d{1,2}))?\s*(万|亿)?\s*元/g,
    ),
  ]
  if (hits.length !== 1 || (s.match(/元/g) || []).length !== 1) return
  const [, n, fraction = '', scale] = hits[0]
  const cents = Number(n.replace(/[,，]/g, '')) * 100 + Number(fraction.padEnd(2, '0'))
  const value = cents * (scale === '万' ? 10000 : scale === '亿' ? 100000000 : 1)
  return Number.isSafeInteger(value) ? value : undefined
}

const txPattern =
  /(交易流水号|银行流水号|流水号|交易编号|转账编号|交易号|交易单号|回单编号)[：:\s]*([A-Za-z\d][A-Za-z\d_-]{2,63})(?![A-Za-z\d_\/-]|\.\d)/g
function transaction(s: string) {
  const keys = [...s.matchAll(txPattern)]
  if (keys.length !== 1) return
  const [, type, id] = keys[0]
  return type + ' ' + id
}

function date(s: string) {
  const hits = [...s.matchAll(/(\d{4})[年./-](\d{1,2})[月./-](\d{1,2})日?/g)]
  if (hits.length !== 1) return
  const [, y, m, d] = hits[0]
  const value = [y, m.padStart(2, '0'), d.padStart(2, '0')].join('-')
  return value
}

const roles = ['付款人', '收款人', '借款人', '出借人', '甲方', '乙方'] as const
function entities(s: string) {
  const people = [
    ...s.matchAll(
      /(付款人|收款人|借款人|出借人|甲方|乙方)[：:\s]*([\u3400-\u9fff]{1,24})(?=[、，,。；;\s]|$)/g,
    ),
  ]
  return roles.map((role) => people.find((r) => r[1] === role)?.[2] || '')
}

function flow(s: string) {
  const verbs = s.replace(/付款人|收款人|转账编号/g, '')
  if (/退款|退回|返还|冲正/.test(verbs)) return '退款'
  const received = /转入|收入|到账|收到/.test(verbs)
  const paid = /转出|支出|支付|付款|交付|转账|实付/.test(verbs)
  return received === paid ? '' : received ? '收款' : '付款'
}

function compare(a: Evidence, b: Evidence, ids: string[]): HintItem[] {
  const x = a.use.quote,
    y = b.use.quote
  const tx = transaction(x)
  if (!tx || tx !== transaction(y)) return []
  const clue = '同一' + tx
  const result: HintItem[] = []
  const xa = amount(x),
    ya = amount(y)
  const xd = date(x),
    yd = date(y)
  const xs = entities(x),
    ys = entities(y)
  const rolesChanged = roles.filter((_, i) => xs[i] && ys[i] && xs[i] !== ys[i])
  if (rolesChanged.length) {
    result.push({
      ids,
      kind: '主体',
      message: clue + ' 的' + rolesChanged.join('、') + '表述不同，请核对身份与角色。',
    })
  }
  if (xd && yd && xd !== yd) {
    result.push({ ids, kind: '时间', message: clue + ' 的日期不同，请核对事件时间与记录时间。' })
  }
  if (xa === undefined || ya === undefined || xa === ya) return result
  const hasMixedScope = ['利息', '本金', '手续费', '余额', '部分', '分笔'].some(
    (v) => x.includes(v) !== y.includes(v),
  )
  const different =
    xs.some((v, i) => v !== ys[i]) ||
    xd !== yd ||
    hasMixedScope ||
    flow(x) !== flow(y) ||
    !flow(x) ||
    [x, y].some((s) => reported(s) || negative(s) || conditional(s))
  const difference = (Math.abs(xa - ya) / 100).toLocaleString('zh-CN', { maximumFractionDigits: 2 })
  const qualifier =
    promised(x) !== promised(y)
      ? '约定与履行口径不同，仅比较记录数值，请核对是否分笔支付。'
      : '请核对原始凭证、交易主体与款项性质。'
  result.push({
    ids,
    kind: '金额',
    message: different
      ? clue + ' 的金额不同，主体、日期、方向或口径仍待核对，暂不计算差额。'
      : clue + '，金额相差 ' + difference + ' 元。' + qualifier,
  })
  return result
}

function statement(a: Evidence, b: Evidence, ids: string[]): HintItem[] {
  const x = a.use.quote,
    y = b.use.quote
  if (transaction(x) !== transaction(y) || normalize(x) === normalize(y)) return []
  if ([x, y].some((t) => [...t.matchAll(txPattern)].length > 1)) return []
  const completed = (t: string) =>
    /已(?:经)?(?:支付|付清|付款|转账|转出|收到|到账|归还|还清|交付)|收到了|付了|转了/.test(t) &&
    !negative(t) &&
    !conditional(t) &&
    !reported(t) &&
    !promised(t)
  const other = completed(x) ? y : completed(y) ? x : ''
  const difference = negative(other)
    ? '否定与履行'
    : conditional(other)
      ? '附条件与履行'
      : promised(other)
        ? '承诺与履行'
        : reported(other)
          ? '转述与履行'
          : ''
  if (!difference) return []
  return [
    {
      ids,
      kind: '陈述',
      message: difference + '表述并存，请核实是否为同一事项、时间及主体。',
      path: '本地模型匹配相似原文，规则提示表述差异。',
    },
  ]
}

export function identity(h: HintItem) {
  return h.kind + '/' + [...h.ids].sort().join('/')
}

export function hints(
  uses: Row[],
  refs: Part[],
  data: Data,
  origin: boolean,
  pairs: string[][] = [],
) {
  const result: HintItem[] = []
  const parts = new Map(refs.map((p) => [p.id, p]))
  const files = new Map(data.items.map((d) => [d.id, d]))
  const seen = new Set<string>()
  const evidence: Evidence[] = []
  for (const use of uses) {
    const part = parts.get(use.ref)
    if (!part || !use.current || use.impact || !part.quote.includes(use.quote) || !use.quote.trim())
      continue
    const doc = files.get(part.item_id)
    if (!doc || part.file_version_id !== doc.file_version_id || doc.source_check !== 'CHECKED')
      continue
    const key = JSON.stringify([use.prop, part.unit_id, use.quote])
    if (seen.has(key)) continue
    seen.add(key)
    evidence.push({ use, part, doc })
  }
  const similar = new Set(pairs.map((pair) => [...pair].sort().join('/')))
  for (const [i, a] of evidence.entries()) {
    for (const b of evidence.slice(i + 1)) {
      if (a.use.prop !== b.use.prop || a.use.ref === b.use.ref) continue
      const ids = [a.use.id, b.use.id]
      if (!origin && similar.has([...ids].sort().join('/'))) result.push(...statement(a, b, ids))
      result.push(...(origin ? origins(a, b, ids) : compare(a, b, ids)))
    }
  }
  return result
}
