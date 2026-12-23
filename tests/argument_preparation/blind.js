function randomId(){
 return [...crypto.getRandomValues(new Uint8Array(6))].map(x=>x.toString(16).padStart(2,'0')).join('');
}
function render(){
 root.innerHTML='<aside>仅负责人保管。每次处理一个案件的一种版本。切换案件、版本或重新抽号前，分别保存匿名包和对照表。工作记录含组别，不得分发。</aside>'+
 '<section><h2>同案配对</h2><p>仅供离线比对。A 为常规分析，B 复用 A 正方稿并加入反方，C 复用 B 双方稿并加入独审。先核对同案快照、权限、截止点、配置及可比费用上限。</p>'+
 grid(field('caseId','案件',cfg.samples.map(c=>c.id))+field('edition','口径',['原始意见','人工修订']))+'<div id="sample"></div>'+
 '<p>只粘贴待评意见，去掉模型、组别、顺序、人员信息及可识别的标题。保留原文引用与意见边界。对未运行或失败的组，在汇总页记录原因，不用空白或编造文本补齐。</p>'+
 fields('group',['A · 常规分析','B · 加入反方','C · 加入独审'])+
 field('checked','检查记录',['已核对前序、版本和费用，已人工检查匿名文本'])+
 '<p><button id="make">随机编排</button><output id="note"></output></p><div id="downloads"></div></section>';
 const sample=()=>{const c=cfg.samples.find(c=>c.id===data.caseId);document.getElementById('sample').innerHTML=c?info(c)+material(c):''};
 sample();
 const selected={caseId:data.caseId||'',edition:data.edition||''};
 const out=document.getElementById('downloads'),note=document.getElementById('note');
 root.oninput=e=>{
  if(['caseId','edition'].includes(e.target.dataset.k)){
   const k=e.target.dataset.k;
   if([0,1,2].some(i=>data['group'+i])&&!confirm('切换会清空当前三份意见，已导出并继续？')){
    data[k]=e.target.value=selected[k];e.target.nextElementSibling.textContent=selected[k]||'—';return;
   }
   selected[k]=data[k];
   for(const k of ['group0','group1','group2']){delete data[k];const el=root.querySelector('[data-k="'+k+'"]');el.value='';el.nextElementSibling.textContent='—'}
   sample();
  }
  out.replaceChildren();note.textContent='';
  if(e.target.dataset.k!=='checked'){
   delete data.checked;const el=root.querySelector('[data-k="checked"]');el.value='';el.nextElementSibling.textContent='—';
  }
 };
 document.getElementById('make').onclick=()=>{
  const texts=[0,1,2].map(i=>(data['group'+i]||'').trim());
  if(!data.caseId||!data.edition||!data.checked||texts.some(s=>!s)){
   note.textContent='请补齐案件、版本、三份意见及核对记录。';return;
  }
  const batch=randomId(),key={batch,caseId:data.caseId,edition:data.edition,groups:{}};
  const items=texts.map((text,i)=>{
   const code=randomId();key.groups[code]='ABC'[i];return {code,text};
  });
  for(let i=2;i>0;i--){
   const j=crypto.getRandomValues(new Uint32Array(1))[0]%(i+1);
   [items[i],items[j]]=[items[j],items[i]];
  }
  const packet={format:'axis-blind-v1',batch,caseId:data.caseId,items};
  note.textContent='编号 '+batch+' · 两份文件请分别保存，同一轮只用一套编号。';
  out.innerHTML='<button id="key">① 负责人保存对照表</button><button id="packet" disabled>② 导出律师匿名包</button>';
  const send=document.getElementById('packet');
  document.getElementById('key').onclick=()=>{download('内部对照-'+batch,key);send.disabled=false};
  send.onclick=()=>download('匿名意见-'+batch,packet);
 };
}
