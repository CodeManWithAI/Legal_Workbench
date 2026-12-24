import { useEffect, useRef, useState, type FormEvent } from 'react'
import { api, Failure } from './api'
import type { Context } from './case-api'
import { fields, PackBody, type Pack, type Groups } from './CauseRules'
import { Field } from './Controls'
import { Badge, Button, Heading, Notice, Section } from './ui'

const stateLabels = { draft: '草稿', review: '审核中', approved: '待发布', published: '已发布' }
const verbs = {
  save: '保存草稿', submit: '提交审核', approve: '审核通过', return: '退回修改',
  publish: '发布版本', disable: '停用规则包', enable: '启用规则包',
}
type Action = keyof typeof verbs
type Item = {
  id: string; revision: number; status: keyof typeof stateLabels; active: boolean
  live: Pack | null; draft: Pack | null; pending: Pack | null
}
type Index = {
  items: Item[]; causes: Groups; today: string; builtins: Pack[]
  history: { id: string; revision: number; action: Action; actor: string; at: string; content: Pack }[]
}

function PackDetail({pack, groups}: {pack: Pack; groups: Groups}) {
  const names = Object.assign({}, ...Object.values(groups))
  return <div className="grid gap-1 text-sm break-words">
    <b>{pack.name} v{pack.version} · {pack.effective} 生效</b>
    <p className="text-muted">适用案由 · {pack.causes.map(code=>names[code]).join('、')}</p>
    <PackBody pack={pack} />
  </div>
}

export function PackAdmin({ctx}: {ctx: Context}) {
  const [index, setIndex] = useState<Index>()
  const [editing, edit] = useState(false)
  const [id, select] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, fail] = useState('')
  const [note, notify] = useState('')
  const intent = useRef({ signature: '', key: '' })
  const {signal, user} = ctx
  const path = '/rule-packs'
  useEffect(() => {
    const controller = new AbortController()
    const request = AbortSignal.any([signal,controller.signal])
    api<Index>(path, {signal:request}).then(data=>{
      if (!request.aborted) {
        setIndex(data)
        select(data.items[0]?.id ?? '')
      }
    }).catch(()=>{if (!request.aborted) fail('无法读取规则包，请刷新并核对管理权限。')})
    return () => controller.abort()
  },[signal])
  const item = index?.items.find(p=>p.id===id)
  const version = item?.revision ?? 0
  const pack = item?.draft ?? item?.pending ?? item?.live
  function open(key: string, form=false) {
    select(key); edit(form); fail(''); notify('')
  }
  async function send(action: Action, content?: object) {
    if (busy) return
    setBusy(true); fail(''); notify('')
    const body = {action,id,content}
    const signature = JSON.stringify([version,body])
    if (intent.current.signature !== signature) intent.current = {signature,key:crypto.randomUUID()}
    try {
      await api(path,{signal,body,key:intent.current.key,revision:version,token:user.csrf_token})
      const next = await api<Index>(path,{signal})
      if (!signal.aborted) {
        setIndex(next); edit(false); notify(verbs[action]+'成功。已确认的案件保留原版本。')
      }
    } catch (err) {
      if (signal.aborted) return
      if (err instanceof Failure && [401,403,404].includes(err.status)) {
        setIndex(undefined); ctx.open('/cases'); return
      }
      fail(err instanceof Failure && err.status===412 ? '版本已变化，请刷新核对后再办理。' :
        err instanceof Failure && err.status===503 ? '回执不明，请刷新查历史，或原样重试。' :
        '操作未完成，请核对规则内容和当前状态。')
    } finally {
      if (!signal.aborted) setBusy(false)
    }
  }
  function save(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const form = new FormData(e.currentTarget)
    const causes = form.getAll('causes')
    if (!causes.length) return fail('请至少选择一个适用案由。')
    void send('save', {...Object.fromEntries(form),causes})
  }
  return <div className="grid min-w-0 gap-4">
    <Heading title="规则包管理" sub="本所专用 · 保存草稿 → 提交审核 → 审核通过 → 发布版本"
      action={<Button tone="primary" disabled={busy || !index} onClick={()=>open(crypto.randomUUID(),true)}>新建规则包</Button>} />
    {error && <Notice>{error}</Notice>}
    {note && <div role="status"><Notice>{note}</Notice></div>}
    {!index && !error && <p>正在读取版本…</p>}
    {index && <div className="grid min-w-0 items-start gap-4 lg:grid-cols-[17rem_minmax(0,1fr)]">
      <div className="grid min-w-0 gap-2">
        {index.items.map(p=>{
          const shown = p.draft ?? p.pending ?? p.live
          return <button key={p.id} disabled={busy} aria-pressed={p.id===id} onClick={()=>open(p.id)}
            className={'rounded-xl border p-4 text-left break-words '+(p.id===id?'border-teal bg-indigo-50':'border-line bg-white')}>
            <b>{shown?.name}</b>
            <div className="mt-1 text-xs text-muted">{stateLabels[p.status]} v{shown?.version} · {!p.active?'已停用':p.live?'生效 v'+p.live.version:'未生效'}</div>
          </button>
        })}
      </div>
      <div className="grid min-w-0 gap-4">
        {editing ? <Section title={item?'编辑规则草稿':'新建规则草稿'} sub="仅填写通用核查规则，请勿录入案件信息。">
          <form key={id} onSubmit={save}>
            <fieldset className="grid min-w-0 gap-4" disabled={busy}>
              <div className="grid gap-3 md:grid-cols-2">
                <Field label="规则包名称"><input name="name" className="field" maxLength={80} required defaultValue={pack?.name} /></Field>
                <Field label="生效日期"><input type="date" className="field" name="effective" required defaultValue={item?.draft?.effective ?? index.today} /></Field>
              </div>
              <details open className="rounded-lg bg-canvas p-3 text-sm">
                <summary className="cursor-pointer font-bold">适用案由 · 可多选</summary>
                {Object.entries(index.causes).map(([group, choices])=><div key={group} className="mt-3">
                  <b>{group}</b>
                  <div className="mt-2 flex flex-wrap gap-2">
                    {Object.entries(choices).map(([key,name])=><label key={key} className="flex items-center gap-1">
                      <input type="checkbox" name="causes" value={key} defaultChecked={pack?.causes.includes(key)} />{name}
                    </label>)}
                  </div>
                </div>)}
              </details>
              <div className="grid gap-3 md:grid-cols-2">
                {fields.map(([key,label,n])=><Field key={key} label={label}>
                  <textarea name={key} rows={2} className="field" required maxLength={n} defaultValue={pack?.[key]} />
                </Field>)}
              </div>
              <div className="flex gap-3"><Button tone="primary" type="submit">保存草稿</Button>
                <Button onClick={()=>open(item?.id ?? index.items[0]?.id ?? '')}>取消</Button></div>
            </fieldset>
          </form>
        </Section> : item && pack && <Section title={stateLabels[item.status]+' · v'+pack.version}
          action={<Badge>{!item.active?'已停用':item.pending?'等待生效':item.live?'生效中 v'+item.live.version:'未发布'}</Badge>}>
          <PackDetail pack={pack} groups={index.causes} />
          {item.live && (item.pending || item.draft) && <details className="mt-4"><summary className="cursor-pointer text-teal">对照当前发布版</summary>
            <PackDetail pack={item.live} groups={index.causes} /></details>}
          <div className="mt-5 flex flex-wrap gap-2 border-t border-line pt-4">
            {!item.pending && ['draft','published'].includes(item.status) && <Button disabled={busy} onClick={()=>edit(true)}>{item.draft?'编辑草稿':'创建新版本'}</Button>}
            {item.status==='draft' && <Button tone="primary" disabled={busy} onClick={()=>send('submit')}>提交审核</Button>}
            {item.status==='review' && <Button tone="primary" disabled={busy} onClick={()=>send('approve')}>审核通过</Button>}
            {item.status==='approved' && <Button tone="primary" disabled={busy} onClick={()=>send('publish')}>发布版本</Button>}
            {['review','approved'].includes(item.status) && <Button disabled={busy} onClick={()=>send('return')}>退回修改</Button>}
            {(item.live || item.pending) && <Button disabled={busy} onClick={()=>send(item.active?'disable':'enable')}>{item.active?'停用规则包':'启用规则包'}</Button>}
          </div>
        </Section>}
        {item && <Section title="版本历史" sub="发布或停用只改变新的匹配结果。已绑定案件需主办另行确认。">
          {index.builtins.filter(p=>p.id===id).map(p=><details key={p.id} className="border-b border-line py-2">
            <summary className="cursor-pointer text-sm">初始内置版本 · v{p.version}</summary>
            <PackDetail pack={p} groups={index.causes} />
          </details>)}
          {index.history.filter(h=>h.id===id).map(h=><details key={h.revision} className="border-b border-line py-2">
            <summary className="cursor-pointer text-sm">{verbs[h.action]} · v{h.content.version}　{h.actor}　{new Date(h.at).toLocaleString('zh-CN')}</summary>
            <PackDetail pack={h.content} groups={index.causes} />
          </details>)}
        </Section>}
      </div>
    </div>}
  </div>
}
