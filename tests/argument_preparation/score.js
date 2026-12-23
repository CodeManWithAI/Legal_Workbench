const editions=['原始意见','人工修订'],groups=['A','B','C'];
const dims=['事实完整性','表述准确性','证据充分性','反向风险','法律适用','举证责任','论证一致性'];
function calculate(key){
 const a=(data[key+'n']||'').trim(),b=(data[key+'d']||'').trim();
 if(!a&&!b)return '未执行';
 if(![a,b].every(v=>/^\d{1,9}$/.test(v))||Number(a)>Number(b))return '核对计数';
 return {n:Number(a),d:Number(b)};
}
function pct(n,d){return (100*n/d).toFixed(2)+'%'}
// 这些分母来自同一批标注。按各组实际输出计数的指标可以有不同分母。
const fixedDenominators=new Set([0,3,4,6,9]);
const matched='已核对，可比较';
function paired(type,v,i){
 const totals=groups.map(()=>({n:0,d:0})),included=[],excluded=[],missed=[];
 for(const c of cfg.samples.filter(c=>c.type===type)){
  const p=c.id+'v'+v;
  const counts=groups.map(g=>calculate(p+'m'+i+g));
  if(i===9)counts.forEach((r,j)=>{
   if(typeof r==='object'&&r.n<r.d)missed.push(c.id+' '+groups[j]);
  });
  let reason='';
  if(counts.includes('核对计数'))reason='核对计数';
  else if(counts.includes('未执行'))reason='三组未填齐';
  else if(fixedDenominators.has(i)&&new Set(counts.map(r=>r.d)).size!==1)reason='标注分母不一致';
  else if(counts.some(r=>!r.d))reason='无样本';
  else if(data[p+'matched']!==matched)reason=data[p+'matched']==='不可比'?'不可比':'待核对配对条件';
  if(reason){excluded.push({id:c.id,reason});continue}
  included.push(c.id);
  counts.forEach((r,j)=>{totals[j].n+=r.n;totals[j].d+=r.d});
 }
 const delta=(a,b)=>included.length?Number((100*(b.n/b.d-a.n/a.d)).toFixed(2)):null;
 return {type,edition:editions[v],metric:cfg.metrics[i][0],direction:cfg.metrics[i][3],
  included,excluded,missed,counts:included.length?Object.fromEntries(groups.map((g,j)=>[g,totals[j]])):null,
  B_minus_A_pp:delta(totals[0],totals[1]),C_minus_B_pp:delta(totals[1],totals[2])};
}
function pairedReport(){
 const types=[...new Set(cfg.samples.map(c=>c.type))];
 return {format:'axis-paired-pilot-v1',practice:true,rows:types.flatMap(t=>
  editions.flatMap((_,v)=>cfg.metrics.map((_,i)=>paired(t,v,i))))};
}
function compare(row){
 const pp=value=>(value>0?'+':'')+value.toFixed(2)+' 个百分点';
 const lines=[];
 if(row.missed.length)lines.push('<output>重大不利证据漏报阻断　'+row.missed.join('、')+'</output>');
 if(row.counts){
  lines.push('配对案件　'+row.included.join('、'));
  lines.push(grid(groups.map(g=>{const {n,d}=row.counts[g];return '<b>'+g+'　'+n+'/'+d+' · '+pct(n,d)+'</b>'}).join('')));
  lines.push('B 相对 A　'+pp(row.B_minus_A_pp)+'　　C 相对 B　'+pp(row.C_minus_B_pp));
 }else lines.push('暂无可配对案件');
 if(row.excluded.length)lines.push('<small>未纳入　'+row.excluded.map(x=>x.id+' '+x.reason).join('，')+'</small>');
 return lines.map(line=>'<div>'+line+'</div>').join('');
}
function refresh(){
 root.querySelectorAll('[data-result]').forEach(el=>{
  const i=Number(el.dataset.result),g=el.dataset.group;
  const results=el.dataset.ids.split('_').map(id=>calculate(id+'v'+editions.indexOf(data.version)+'m'+i+g));
  const valid=results.filter(x=>typeof x==='object');
  const n=valid.reduce((t,x)=>t+x.n,0),d=valid.reduce((t,x)=>t+x.d,0);
  const issue=results.includes('核对计数'),missing=results.length-valid.length;
  let label=issue?'核对计数':!valid.length?'未执行':!d?'无样本':n+'/'+d+' · '+pct(n,d);
  if(results.length>1&&!issue)label+='（已填 '+valid.length+'/'+results.length+' 案）';
  if(i===9&&n<d)label+=' · 漏报阻断';
  if(i===9&&(!d||missing))label+=' · 待核';
  el.textContent=label;
 });
 const c=cfg.samples.find(x=>x.id===data.caseId),v=editions.indexOf(data.version);
 if(c&&v>=0)root.querySelectorAll('[data-pair]').forEach(el=>{
  el.innerHTML=compare(paired(c.type,v,Number(el.dataset.pair)));
 });
}
function result(ids,i,g){
 return '<output data-ids="'+ids+'" data-result="'+i+'" data-group="'+g+'"></output>';
}
function render(){
 root.innerHTML='<aside>仅负责人揭盲后填写。逐案保存两个口径，导出包含所有已填案件。手工核对编号和计数。漏报重大不利证据立即阻断。未冻结阈值或数据不全时不得给出通过结论。</aside>'+
 '<section>'+grid(field('caseId','当前案件',cfg.samples.map(c=>c.id))+field('version','口径',editions))+
 '<button id="paired">导出五类案件配对统计</button><small>仅含计数、差值和未纳入原因。请另存本页填写记录。</small><div id="work"></div></section>';
 document.getElementById('paired').onclick=()=>download('案轴-试标配对统计-'+Date.now(),pairedReport());
 root.onchange=e=>{if(['caseId','version'].includes(e.target.dataset.k))work()};
 work();
}
function work(){
 const c=cfg.samples.find(x=>x.id===data.caseId),v=editions.indexOf(data.version);
 const el=document.getElementById('work');
 if(!c||v<0){el.textContent='请选择案件和口径。';return}
 const p=c.id+'v'+v,ids=cfg.samples.filter(x=>x.type===c.type).map(x=>x.id).join('_');
 el.innerHTML='<h2>'+info(c)+'　/　'+data.version+'</h2>'+
 fields(p+'meta',['对照表批号、争点、两份评阅及裁决编号','快照、配置、预算、阈值版本和配对条件','越权、虚构法源、假设冒充陈述、跳过必查仍批准或重复扣费，任一出现即阻断并登记'])+
 field(p+'matched','已核对同案材料、权限、时点、可比预算和三组原稿衔接',[matched,'不可比'])+
 '<h3>运行记录</h3>'+grid(groups.map(g=>field(p+'run'+g,g+' · 版本、模型、调用数、用量、耗时、费用、未查率及失败原因')).join(''))+
 '<h3>逐案计数</h3><p>两栏分别填分子和分母。留空为未执行，0 / 0 为无样本。未评、未裁定与无发现分开记录。攻击点按目标、实质理由与交易对象去重。</p>'+
 cfg.metrics.map(([label,n,d,dir],i)=>'<details><summary>'+label+'　'+dir+'</summary><p>'+n+' / '+d+'</p>'+
 grid(groups.map(g=>{const k=p+'m'+i+g;return '<article><b>'+g+'</b>　'+result(c.id,i,g)+field(k+'n','分子','count')+field(k+'d','分母','count')+'</article>'}).join(''))+
 fields(p+'diff'+i+'_',['B 对 A 新增与丢失编号','C 对 B 修复、误删及遗留编号','漏报、误报、待裁定、未评、否决项及依据'])+'</details>').join('')+
 '<details><summary>独审七项对照</summary><p>按维度分别填双方植错检出数与总数、无错对照误报数与总数、修复建议认可数与总数、换序前后变化及未查原因。</p>'+fields(p+'dim',dims)+'</details>'+
 '<details><summary>补证效果</summary><p>仅已执行且完成效果复核的事项进入效果分母。</p>'+rows(p+'gap',(k,i)=>fields(k,['缺口 '+i+' · 编号、计划与核查目标',['执行状态',['计划中','未取得','已执行未复核','已执行并复核']],'复核依据、无变化、缩小、消除或新增风险']))+'</details>'+
 '<hr><h2>'+c.type+' · '+data.version+' · 同案配对</h2><p>仅比较核对过配对条件、三组计数有效且分母均非零的同一批案件。按组累加分子、分母后计算差值。无依据攻击率越低越好。差值不代表达到验收标准。</p>'+
 cfg.metrics.map(([name],i)=>'<article><b>'+name+'</b><div data-pair="'+i+'"></div></article>').join('')+
 '<hr><h2>各组填写进度</h2><p>各组单独汇总，包含尚未配对的案件。请勿跨组比较此处百分比。</p>'+
 cfg.metrics.map(([name],i)=>'<article><b>'+name+'</b>'+grid(groups.map(g=>'<div>'+g+'　'+result(ids,i,g)+'</div>').join(''))+'</article>').join('');
 refresh();
}
