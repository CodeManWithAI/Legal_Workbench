import { useState } from 'react'
import { Button, Section, Notice } from './ui'
import { Field } from './Controls'
import { localDate } from './case-api'
import { size, sha, type Source, type Settings, type Prior } from './intake-api'

type Entry = { file: File; item_key: string; source: Source }
type Props = {
  opts: Settings
  prior?: Prior
  busy: boolean
  start: (key: string, payload: object, entries: Entry[]) => Promise<void>
  close: () => void
}
export function Draft({ opts, prior, busy, start, close }: Props) {
  const [entries, setEntries] = useState<Entry[]>([])
  const [defaults, setDefaults] = useState<Source>({
    provider_name: '', provider_org: '', unknown_reason: '', source_type: '当事人',
    receiver_id: '', delivery_channel: '当面', received_at: '', copy_kind: '副本',
    sensitivity: (opts.grants.upload?.levels ?? ['L1'])[0],
  })
  const [message, setMessage] = useState('')
  const [waiting, setWaiting] = useState(false)
  const [key, setKey] = useState<string>(() => crypto.randomUUID())
  const { limits: l } = opts
  const levels = opts.grants.upload?.levels ?? ['L1', 'L2', 'L3']
  const tasks = opts.tasks.filter(
    (t) => t.owner_id === opts.viewer && t.state === 'open' && t.kind === 'supplement',
  )
  const total = entries.reduce((a, e) => a + e.file.size, 0)
  const formats = opts.formats ?? ['pdf', 'jpg', 'jpeg', 'png']
  const ext = (file: File) =>
    file.name.includes('.') ? file.name.split('.').pop()!.toLowerCase() : ''
  function pick(files: File[]) {
    setMessage('')
    if (
      files.length + entries.length > (prior ? 1 : l.max_items) ||
      files.reduce((a, f) => a + f.size, total) > l.max_batch
    )
      return setMessage('超出本批件数或总大小限制。')
    const invalid = files.filter((f) => !f.size || f.size > l.max_file || !formats.includes(ext(f)))
    if (invalid.length)
      setMessage(
        invalid
          .map(
            (f) =>
              f.name +
              ' · ' +
              size(f.size) +
              ' · ' +
              (!f.size ? '空文件' : f.size > l.max_file ? '超出单件限制' : '不支持的格式'),
          )
          .join('，') + '。已排除这些文件。',
      )
    files = files.filter((f) => !invalid.includes(f))
    if (!files.length) return
    setKey(crypto.randomUUID())
    setEntries([
      ...entries,
      ...files.map((file) => ({
        file,
        item_key: crypto.randomUUID(),
        source: {
          provider_name: '',
          provider_org: '',
          unknown_reason: '',
          source_type: '当事人',
          receiver_id: '',
          delivery_channel: '当面',
          received_at: '',
          copy_kind: '副本',
          sensitivity: levels[0],
        },
      })),
    ])
  }
  function updateDefault(field: keyof Source, value: string) {
    setDefaults((value0) => ({ ...value0, [field]: value }))
  }
  function applyDefaults() {
    setEntries((rows) => rows.map((row) => ({ ...row, source: { ...row.source, ...defaults } })))
    setKey(crypto.randomUUID())
  }
  function fillCurrent() {
    const person = opts.people.find((p) => p.owner_id === opts.viewer)
    setDefaults((value0) => ({
      ...value0,
      receiver_id: person?.receiver_id || value0.receiver_id,
      received_at: localDate(Date.now()),
    }))
  }
  return (
    <Section
      title={prior ? '补正 · ' + prior.name : '新建收件单'}
      sub="01 选件与来源　→　02 传输　→　03 确认提交　→　04 逐件回执"
    >
      <form
        onChange={() => setKey(crypto.randomUUID())}
        onSubmit={async (e) => {
          e.preventDefault()
          if (!entries.length || busy || waiting) return
          const data = new FormData(e.currentTarget)
          setWaiting(true)
          try {
            const items = []
            for (const { source, file, item_key } of entries) {
              const { provider_name, provider_org, unknown_reason, ...other } = source
              if (
                Boolean(provider_name.trim() || provider_org.trim()) ===
                Boolean(unknown_reason.trim())
              ) {
                setMessage('每件请填写提供人或机构。来源不明时仅填未知原因。')
                return
              }
              items.push({
                ...other,
                provider_name: provider_name || null,
                provider_org: provider_org || null,
                unknown_reason: unknown_reason || null,
                received_at: new Date(source.received_at).toISOString(),
                item_key,
                original_name: file.name,
                size_bytes: file.size,
                sha256: await sha(file),
                ...(prior ? { prior_item_id: prior.id, change_reason: data.get('reason') } : {}),
              })
            }
            await start(
              key,
              {
                items,
                task_id: data.get('task') || null,
                prior_submission_id: prior?.batch || null,
              },
              entries,
            )
          } catch {
            setMessage('文件读取失败，请重新选择。')
          } finally {
            setWaiting(false)
          }
        }}
      >
        <fieldset disabled={waiting || busy} className="grid min-w-0 gap-4">
          {(tasks.length > 0 || opts.grants.upload?.kind === 'task') && (
            <Field label="关联补证任务">
              <select className="field" name="task" required={opts.grants.upload?.kind === 'task'}>
                <option value="">选择任务</option>
                {tasks.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.title}
                  </option>
                ))}
              </select>
            </Field>
          )}
          {prior && (
            <Field label="更正原因">
              <input className="field" name="reason" maxLength={255} required />
            </Field>
          )}
          <div
            className="grid gap-2 p-5 border border-dashed border-teal bg-paper rounded-xl text-center"
            data-drop="files"
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault()
              if (!busy && !waiting) pick(Array.from(e.dataTransfer.files))
            }}
          >
            <strong>拖放文件到这里，或选择文件</strong>
            <span className="text-xs text-muted">
              {formats.map((f) => f.toUpperCase()).join(' / ')}　单件 ≤ {size(l.max_file)}　每批 ≤{' '}
              {prior ? 1 : l.max_items} 件 · {size(l.max_batch)}
            </span>
            <input
              aria-label="选择材料"
              className="mx-auto max-w-full file:mr-2 file:rounded-lg file:bg-teal file:px-4 file:py-2 file:text-white"
              type="file"
              multiple={!prior}
              accept={formats.map((f) => '.' + f).join(',')}
              onChange={(e) => {
                pick(Array.from(e.target.files ?? []))
                e.target.value = ''
              }}
            />
          </div>
          {entries.length > 0 && (
            <div className="grid gap-3 rounded-xl border border-teal/30 bg-paper p-4">
              <div className="flex flex-wrap items-center gap-2">
                <b>批次默认信息</b>
                <span className="text-xs text-muted">填写一次后应用到全部材料，单件仍可单独修改</span>
                <Button type="button" onClick={fillCurrent}>当前账号和时间</Button>
                <Button type="button" tone="primary" onClick={applyDefaults}>一键应用到全部材料</Button>
              </div>
              <div className="grid min-w-0 gap-3 sm:grid-cols-2 xl:grid-cols-3">
                {([['provider_name', '提供人'], ['provider_org', '提供机构']] as const).map(([key, label]) => (
                  <Field key={key} label={label}><input className="field" value={defaults[key]} maxLength={255} onChange={(e) => updateDefault(key, e.target.value)} /></Field>
                ))}
                <Field label="来源类型"><select className="field" value={defaults.source_type} onChange={(e) => updateDefault('source_type', e.target.value)}>{['当事人', '第三方', '法院', '本所', '其他'].map(v => <option key={v}>{v}</option>)}</select></Field>
                <Field label="交付渠道"><select className="field" value={defaults.delivery_channel} onChange={(e) => updateDefault('delivery_channel', e.target.value)}>{['当面', '微信', '邮件', '快递', '其他'].map(v => <option key={v}>{v}</option>)}</select></Field>
                <Field label="材料形态"><select className="field" value={defaults.copy_kind} onChange={(e) => updateDefault('copy_kind', e.target.value)}>{['副本', '原件', '电子原件', '扫描件', '照片'].map(v => <option key={v}>{v}</option>)}</select></Field>
                <Field label="实际接收人"><select className="field" value={defaults.receiver_id} onChange={(e) => updateDefault('receiver_id', e.target.value)}><option value="">请选择</option>{opts.people.map(p => <option key={p.receiver_id} value={p.receiver_id}>{p.display_name}</option>)}</select></Field>
                <Field label={'接收时间 · ' + Intl.DateTimeFormat().resolvedOptions().timeZone}><input type="datetime-local" className="field" value={defaults.received_at} max={localDate(Date.now())} onChange={(e) => updateDefault('received_at', e.target.value)} /></Field>
                <Field label="敏感等级"><select className="field" value={defaults.sensitivity} onChange={(e) => updateDefault('sensitivity', e.target.value)}>{levels.map(v => <option key={v}>{v}</option>)}</select></Field>
              </div>
            </div>
          )}
          {entries.map(({ file, item_key, source: s }, idx) => {
            const detail = opts.format_details?.[ext(file)]
            const change = (field: keyof Source, value: string) =>
              setEntries(
                entries.map((x, j) =>
                  j === idx ? { ...x, source: { ...x.source, [field]: value } } : x,
                ),
              )
            const field = (k: keyof Source, label: string, values?: string[]) => (
              <Field label={label}>
                {values ? (
                  <select
                    className="field"
                    value={s[k]}
                    onChange={(e) => change(k, e.target.value)}
                  >
                    {values.map((v) => (
                      <option key={v}>{v}</option>
                    ))}
                  </select>
                ) : (
                  <input
                    className="field"
                    value={s[k]}
                    maxLength={255}
                    onChange={(e) => change(k, e.target.value)}
                  />
                )}
              </Field>
            )
            return (
              <fieldset
                key={item_key}
                className="min-w-0 grid gap-3 border-b border-line pb-4 sm:grid-cols-2 xl:grid-cols-3"
              >
                <div className="col-span-full flex flex-wrap items-center gap-3">
                  <strong className="break-all">
                    {idx + 1}. {file.name}
                  </strong>
                  {size(file.size)}
                  {detail && (
                    <span className="text-xs text-muted">
                      {detail.check ? '可检查' : '待恢复检查'} ·{' '}
                      {detail.parse ? '可自动解析' : '自动解析暂不可用'}
                      {detail.note && ' · ' + detail.note}
                    </span>
                  )}
                  {!idx && entries.length > 1 && (
                    <Button
                      onClick={() => {
                        setKey(crypto.randomUUID())
                        setEntries(entries.map((x) => ({ ...x, source: { ...s } })))
                      }}
                    >
                      来源应用到全部
                    </Button>
                  )}
                  <button
                    type="button"
                    className="ml-auto text-rust"
                    onClick={() => {
                      setKey(crypto.randomUUID())
                      setEntries(entries.filter((x) => x.item_key !== item_key))
                    }}
                  >
                    移除
                  </button>
                </div>
                {field('provider_name', '提供人')}
                {field('provider_org', '提供机构')}
                {field('unknown_reason', '来源不明原因')}
                {field('source_type', '来源类型', ['当事人', '第三方', '法院', '本所', '其他'])}
                {field('delivery_channel', '交付渠道', ['当面', '微信', '邮件', '快递', '其他'])}
                {field('copy_kind', '材料形态', ['副本', '原件', '电子原件', '扫描件', '照片'])}
                <Field label="实际接收人">
                  <select
                    className="field"
                    required
                    value={s.receiver_id}
                    onChange={(e) => change('receiver_id', e.target.value)}
                  >
                    <option value="">请选择</option>
                    {opts.people.map((p) => (
                      <option key={p.receiver_id} value={p.receiver_id}>
                        {p.display_name}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label={'接收时间 · ' + Intl.DateTimeFormat().resolvedOptions().timeZone}>
                  <input
                    type="datetime-local"
                    required
                    className="field max-w-full"
                    max={localDate(Date.now())}
                    value={s.received_at}
                    onChange={(e) => change('received_at', e.target.value)}
                  />
                </Field>
                {field('sensitivity', '敏感等级', levels)}
              </fieldset>
            )
          })}
          {message && <Notice tone="red">{message}</Notice>}
          <div className="flex gap-2 flex-wrap items-center">
            <span className="mr-auto">
              {entries.length} 件 · {size(total)}
            </span>
            <Button onClick={close}>取消</Button>
            <Button type="submit" disabled={!entries.length} tone="primary">
              {waiting ? '正在核对…' : '确认来源并传输'}
            </Button>
          </div>
        </fieldset>
      </form>
    </Section>
  )
}
