import { useState, useSyncExternalStore } from 'react'
import { createPortal } from 'react-dom'
import { Modal } from './Controls'
import { Button } from './ui'
import type { FileOption } from './parsing'

const modes = {
  local: ['纯本地模式', '全部材料只在本机解析，不调用外部解析服务。'],
  cloud: ['云端高精度模式', '获准的材料优先使用 MinerU 或千问 Omni，其余材料在本地处理。'],
  hybrid: ['智能混合模式', '按格式与敏感等级筛选，仅在本地识别质量不足时使用外部模型。'],
  manual: ['手动指定模式', '每次开始解析前，为每份材料选择可用的引擎。'],
}
type Mode = keyof typeof modes
const key = (id: string) => 'caseaxis:parsing:' + id
function listen(refresh: () => void) {
  window.addEventListener('storage', refresh)
  window.addEventListener('parsing-mode', refresh)
  return () => {
    window.removeEventListener('storage', refresh)
    window.removeEventListener('parsing-mode', refresh)
  }
}
export function useMode(id: string) {
  return useSyncExternalStore(listen, () => {
    let value
    try { value = localStorage.getItem(key(id)) } catch { return 'local' as const }
    return value && Object.hasOwn(modes, value) ? value as Mode : 'cloud'
  })
}
export function ParsingSettings({ id }: { id: string }) {
  const current = useMode(id)
  const [draft, setDraft] = useState<Mode>()
  const [error, setError] = useState(false)
  function save() {
    if (!draft) return
    try {
      localStorage.setItem(key(id), draft)
      window.dispatchEvent(new Event('parsing-mode'))
      setDraft(undefined)
    } catch { setError(true) }
  }
  return <>
    <button type="button" className="desk-logout" title="系统设置" aria-label="系统设置"
      onClick={() => {setDraft(current); setError(false)}}>
      <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
        <path d="M3 7h4m5 0h9M3 17h9m5 0h4" /><circle cx="9.5" cy="7" r="2.5"/><circle cx="14.5" cy="17" r="2.5"/>
      </svg><span>系统设置</span>
    </button>
    {draft && createPortal(<Modal title="系统设置" close={() => setDraft(undefined)}>
      <fieldset className="grid gap-3">
        <legend className="mb-3 font-bold">材料解析</legend>
        {(Object.keys(modes) as Mode[]).map(m =>
          <label key={m} className={'flex cursor-pointer items-start gap-3 rounded-xl border p-3 ' +
            (m === draft ? 'border-teal bg-paper' : 'border-line')}>
            <input type="radio" name="parse-mode" className="mt-1 accent-teal" checked={draft === m}
              onChange={() => setDraft(m)} />
            <span><b>{modes[m][0]}</b><span className="mt-1 block text-sm text-muted">{modes[m][1]}</span></span>
          </label>)}
      </fieldset>
      <p className="my-4 text-sm text-muted">仅保存到当前浏览器的本人账号。外发须在解析预览中另行确认。切换模式不改变已提交任务。</p>
      {error && <p role="alert">浏览器无法保存设置，请检查存储权限。</p>}
      <div className="flex justify-end gap-3"><Button onClick={() => setDraft(undefined)}>取消</Button>
        <Button tone="primary" onClick={save}>保存设置</Button></div>
    </Modal>,document.body)}
  </>
}

export function useEngines(id: string, files: (FileOption | undefined)[], revision: string) {
  const mode = useMode(id)
  const [manual, choose] = useState<Record<string,string>>({})
  const [consent, confirm] = useState('')
  const routes: Record<string,string> = {}
  const rows = files.map(f => {
    if (!f) return null
    const provider = f.provider
    const engine = provider && mode !== 'local' && (mode !== 'manual' || manual[f.item_id] === provider)
      ? provider : 'local'
    if (engine !== 'local') routes[f.item_id] = engine
    const label = provider === 'mineru' ? 'MinerU VLM' : '千问 Omni'
    return <li key={f.item_id} className="break-all border-b border-line py-2">
      <b>{f.name}</b>
      {mode === 'manual' && provider
        ? <select aria-label={f.name + '解析引擎'} className="field mt-1" value={engine}
            onChange={e => { confirm(''); choose({...manual,[f.item_id]:e.target.value}) }}>
            <option value="local">本地解析</option><option value={provider}>{label}</option></select>
        : <p className="text-sm text-muted">{engine === 'local'
          ? '本地解析' + (mode !== 'local' && f.local_reason ? ' · ' + f.local_reason : '')
          : (mode === 'hybrid' ? '需要增强时使用 ' : '优先使用 ') + label}</p>}
    </li>
  })
  const count = Object.keys(routes).length
  const signature = JSON.stringify([mode,revision,routes])
  const request = count ? {local_only:false, mode, routes, confirmed:true} : {local_only:true}
  const preview = <>
    <p className="font-bold">{modes[mode][0]} · {files.length} 件</p>
    <ul className="max-h-48 overflow-auto">{rows}</ul>
    {count ? <label className="flex items-start gap-2 text-rust">
      <input type="checkbox" className="mt-1" checked={consent === signature}
        onChange={e => confirm(e.target.checked ? signature : '')}/>
      我确认上述 {count} 件材料允许外发。
      {Object.values(routes).includes('mineru') && '文档、图片或 PDF 页面交给 MinerU。'}
      {Object.values(routes).includes('omni') && '语音片段和视频关键帧交给千问 Omni。'}
      仅限已配置的零付费额度。
    </label> : <p>本次解析仅使用本地处理 · 预计外部服务费用 ¥0</p>}
  </>
  return { request, preview, blocked: count > 0 && consent !== signature, reset: () => {confirm(''); choose({})} }
}
