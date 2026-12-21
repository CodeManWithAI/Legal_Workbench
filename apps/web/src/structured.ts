import { Unzip, UnzipInflate } from 'fflate'
import type { Position } from './parsing'

type Excerpt = { before?: string; original: string; after?: string }
type Reader = (location: Position) => Excerpt

const fail = (): never => {
  throw Error('无法核对原件位置')
}
const decode = (b: Uint8Array) => new TextDecoder('utf-8', { fatal: true }).decode(b)

// 仅从已经过安全检查、摘要核验的原件中读取目标 XML。忽略附件和外部引用。
function archive(data: Uint8Array) {
  const files = new Map<string, Uint8Array>()
  let size = 0
  let members = 0
  const stream = new Unzip((f) => {
    if (++members > 2048) fail()
    if (
      !/^(word\/document|xl\/(workbook|sharedStrings|worksheets\/sheet\d+))\.xml$|^xl\/_rels\/workbook\.xml\.rels$/.test(
        f.name,
      )
    )
      return
    const pieces: Uint8Array[] = []
    let length = 0
    f.ondata = (err, chunk, final) => {
      if (err) fail()
      size += chunk.byteLength
      if (size > 24 * 1024 * 1024) fail()
      pieces.push(chunk)
      length += chunk.byteLength
      if (!final) return
      if (files.has(f.name)) fail()
      const bytes = new Uint8Array(length)
      let offset = 0
      for (const part of pieces) {
        bytes.set(part, offset)
        offset += part.byteLength
      }
      files.set(f.name, bytes)
    }
    f.start()
  })
  stream.register(UnzipInflate)
  for (let i = 0; i < data.length; i += 4096) {
    stream.push(data.subarray(i, i + 4096), i + 4096 >= data.length)
  }
  return (key: string) => {
    const text = decode(files.get(key) || fail())
    if (/<!DOCTYPE|<!ENTITY/i.test(text)) fail()
    const xml = new DOMParser().parseFromString(text, 'application/xml')
    if (xml.querySelector('parsererror')) fail()
    return xml
  }
}
type Node = XMLDocument | Element
const tags = (node: Node, tag: string) => Array.from(node.getElementsByTagNameNS('*', tag))
const text = (node: Node) =>
  tags(node, 't')
    .map((t) => t.textContent)
    .join('')
const child = (e: Element, tag: string) => Array.from(e.children).filter((c) => c.localName === tag)
const at = (e: Element, tag: string, n?: number) => child(e, tag)[(n ?? 0) - 1] || fail()

export function readOriginal(name: string, bytes: Uint8Array): Reader {
  if (/\.txt$/i.test(name)) {
    const lines = decode(bytes).split(/\r\n|\r|\n/)
    return ({ line }) => {
      if (!line || line > lines.length) return fail()
      return { before: lines[line - 2], original: lines[line - 1], after: lines[line] }
    }
  }
  if (/\.json$/i.test(name)) {
    const messages = JSON.parse(decode(bytes)).messages
    if (!Array.isArray(messages)) fail()
    return ({ message_id, order }) => {
      const matches = messages.filter(
        (v: { id: string; order: number }) => v.id === message_id && v.order === order,
      )
      if (!message_id || matches.length !== 1) return fail()
      const n = messages.indexOf(matches[0])
      const row = (i: number) => JSON.stringify(messages[i], null, 2)
      return { before: row(n - 1), original: row(n), after: row(n + 1) }
    }
  }
  const xml = archive(bytes)
  if (/\.docx$/i.test(name)) {
    const body = tags(xml('word/document.xml'), 'body')[0] || fail()
    const paragraphs = child(body, 'p')
    return ({ paragraph, table, row, column }) => {
      if (table) {
        const tr = at(at(body, 'tbl', table), 'tr', row)
        // Word 的列号按逻辑网格计，不能把合并格当成一个物理列。
        const span = (node: Element, tag: string, fallback: number) => {
          const size = tags(node, tag)[0]?.getAttribute('w:val')
          return size == null ? fallback : Number(size)
        }
        let n = span(tr, 'gridBefore', 0) + 1
        for (const tc of child(tr, 'tc')) {
          if (n === column) return { original: child(tc, 'p').map(text).join('\n') }
          n += span(tc, 'gridSpan', 1)
        }
        return fail()
      }
      if (!paragraph || !paragraphs[paragraph - 1]) return fail()
      return {
        before: paragraph > 1 ? text(paragraphs[paragraph - 2]) : '',
        original: text(paragraphs[paragraph - 1]),
        after: paragraphs[paragraph] ? text(paragraphs[paragraph]) : '',
      }
    }
  }
  if (!/\.xlsx$/i.test(name)) return fail()
  const sheets = tags(xml('xl/workbook.xml'), 'sheet')
  const relations = tags(xml('xl/_rels/workbook.xml.rels'), 'Relationship')
  let strings: Element[] | undefined
  let worksheet: XMLDocument | undefined
  let path = ''
  return ({ sheet, cell, range }) => {
    const tab = sheets.find((s) => s.getAttribute('name') === sheet) || fail()
    const id = tab.getAttribute('r:id') || fail()
    const rel = relations.find((v) => v.getAttribute('Id') === id) || fail()
    const target = rel.getAttribute('Target') || fail()
    if (rel.getAttribute('TargetMode') === 'External') fail()
    if (target !== path || !worksheet) {
      worksheet = xml(target.startsWith('/') ? target.slice(1) : 'xl/' + target)
      path = target
    }
    const cells = tags(worksheet, 'c')
    const display = (c: Element) => {
      const val = tags(c, 'v')[0]?.textContent ?? ''
      if (c.getAttribute('t') === 's') {
        strings ??= tags(xml('xl/sharedStrings.xml'), 'si')
        return text(strings[Number(val)] || fail())
      }
      if (c.getAttribute('t') === 'inlineStr') return text(c)
      const formula = tags(c, 'f')[0]
      return formula ? '公式 ' + formula.textContent + '　缓存值 ' + (val || '未知') : val
    }
    const c = cells.find((v) => v.getAttribute('r') === (cell || range?.split(':')[0])) || fail()
    const row = child(c.parentElement!, 'c')
    const n = row.indexOf(c)
    const list = (group: Element[]) =>
      group.map((x) => x.getAttribute('r') + '　' + display(x)).join('\n')
    const end = range?.split(':')[1]
    const last = end ? row.findIndex((v) => v.getAttribute('r') === end) : -1
    const stop = last > n ? last + 1 : n + 1
    return {
      before: list(row.slice(Math.max(0, n - 6), n)),
      original: list(row.slice(n, stop)),
      after: list(row.slice(stop, stop + 6)),
    }
  }
}
