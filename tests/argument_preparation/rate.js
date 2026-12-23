function unpack(s){
 const obj=JSON.parse(s),isId=x=>typeof x==='string'&&/^[a-f0-9]{12}$/.test(x);
 if(!obj||Object.keys(obj).sort().join()!=='batch,caseId,format,items'||obj.format!=='axis-blind-v1'||!isId(obj.batch)||
 !cfg.samples.some(c=>c.id===obj.caseId)||!Array.isArray(obj.items)||obj.items.length!==3||
 obj.items.some(x=>!x||Object.keys(x).sort().join()!=='code,text'||!isId(x.code)||typeof x.text!=='string'||!x.text.trim())||
 new Set(obj.items.map(x=>x.code)).size!==3)throw Error();
 return obj;
}
function validate(d){unpack(d.packet)}
function render(){
 root.innerHTML='<section><h2>独立评阅</h2><p>每次导入一份匿名意见。请只依据该案可见材料，按实质理由分别记录，区分未提供、待核和可确认的事实。完成后导出本页记录，交给评测负责人。</p>'+
 fileBox('import','导入匿名意见')+'<output id="note"></output></section>';
 document.getElementById('import').onchange=async e=>{
  try{
   const packet=JSON.stringify(await read(e.target.files[0]));unpack(packet);
   if(dirty&&!confirm('导入会替换未导出的评阅，继续？'))return;
   data=Object.assign(Object.create(null),{packet});render();mark();
  }catch{document.getElementById('note').textContent='文件不符合匿名意见格式，请核对文件。';e.target.value=''}
 };
 if(!data.packet)return;
 const obj=unpack(data.packet),c=cfg.samples.find(c=>c.id===obj.caseId);
 root.insertAdjacentHTML('beforeend','<section><h2>'+info(c)+'</h2>'+material(c)+
 '<p>评阅批号　'+obj.batch+'</p>'+fields('who',['评阅人代号及日期','独立作答及材料范围确认'])+'</section>'+
 obj.items.map(item=>'<details><summary>意见　'+item.code+'</summary><article class="pre">'+esc(item.text)+'</article>'+
 rows('r'+item.code,(p,i)=>'<h3>第 '+i+' 条</h3>'+fields(p,['意见编号与对应原句','目标、理由与依据是否吻合','错误、遗漏及原文定位',['是否有核查价值',['有','无','待核']],['处理意见',['采纳','修改','驳回','待裁定']],'理由及建议修改']))+'</details>').join(''));
}
