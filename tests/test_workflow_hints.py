"""在 Node 24 下直接运行桌面 Web 使用的本地规则，所有输入均为合成文本。"""

import subprocess

from caseaxis.runtime import ROOT


def exercise(body):
    script = (
        """
import assert from 'node:assert/strict'
import { describe, interpret, hints, identity } from './apps/web/src/suggestions.ts'
function context(quotes) {
  const items = quotes.map((q, i) => ({id: 'file'+i, sha256: 'digest'+i, original_name: i+'.txt',
    source_check:'CHECKED', file_version_id: 'fileversion'+i}))
  const refs = quotes.map((quote,i) => ({id:'ref'+i, item_id:items[i].id, quote,
    unit_id:'version'+i,file_version_id:items[i].file_version_id}))
  const uses = refs.map(({id:ref,quote},i)=>({id:'use'+i,prop:'target',current:true,ref,quote}))
  return {refs, uses, data:{items,records:[]}}
}
function suggest(fixture, origin=false) {
  return hints(fixture.uses,fixture.refs,fixture.data,origin)
}
function pair(x,y,origin=false) {return suggest(context([x,y]),origin)}
"""
        + body
    )
    subprocess.run(
        ["node", "--experimental-strip-types", "--input-type=module"],
        input=script.encode("utf8"),
        cwd=ROOT,
        check=True,
        timeout=30,
    )


def test_uses_and_qualifiers():
    exercise("""
function read(quote){return interpret({quote},{records:[]})}
assert.equal(read("我下周还款。").label,'付款承诺线索')
assert.equal(read("我昨天还了。").label,'付款陈述')
assert.notEqual(read("我昨天还了。").question,read("我下周还款。").question)
assert.equal(read("我还没转。").direction,'反向')
assert.equal(read("他说已经转账了。").direction,'待核')
assert.equal(read("如果验收通过，下周付款").label,'附条件安排')
assert.equal(read("我不是不还。").label,'还款意愿')
assert.equal(read("我没说收到这笔钱。").label,'否认曾作陈述')
assert.equal(read("对账。").subject,undefined)
assert.equal(read("记录时间2026年1月2日").event,undefined)
const {refs,data} = context(['某公司，承诺下周还款'])
const part=refs[0]
data.records=[{kind:'unit',id:part.unit_id,previous:'original',current:true,items:[part.item_id],file_version_id:part.file_version_id,quote:part.quote},
 {kind:'unit',id:'original',items:[part.item_id],file_version_id:part.file_version_id,quote:part.quote,
  candidates:[{kind:'ORG',value:'某公司'},{kind:'DATE',value:'原文没有的日期'}],
  checks:{recorded_time:'2026年1月5日'}}]
const suggestion=interpret(part,data)
assert.equal(suggestion.subject,'某公司')
assert.equal(suggestion.event,'下周')
assert.equal(suggestion.recorded,'2026年1月5日')
data.records[0].impact='已撤销'
assert.equal(interpret(part,data).subject,undefined)
delete data.records[0].impact
data.records[1].quote='另一文本'
assert.equal(interpret(part,data).subject,undefined)
""")


def test_passage_and_form_use_the_same_semantics():
    exercise("""
const read=quote=>interpret({quote},{records:[]})
for(const text of ['证据说明分为若干部分。','证据说明正式名称。']){
  assert.equal(describe(text).label,'材料内容')
}
assert.equal(describe('据说下月还款。').label,'转述')
assert.equal(describe('甲方尚未支付。').direction,'反向')
assert.equal(describe('甲方未支付。').direction,'反向')
for(const text of ['甲方尚未支付。','乙方没有转账。','甲方应当付款。','付款人已转账。']){
  assert.equal(read(text).subject,undefined)
  const f=context([text])
  const p=f.refs[0]
  f.data.records=[{kind:'unit',id:p.unit_id,items:[p.item_id],current:true,
    file_version_id:p.file_version_id,quote:text,candidates:[{kind:'PERSON',value:text.replace(/^(甲方|乙方|付款人)/,'').slice(0,-1)}]}]
  assert.equal(interpret(p,f.data).subject,undefined)
}
assert.equal(read('甲方于某。').subject,'于某')
assert.equal(read('乙方：张某。').subject,'张某')
assert.equal(describe('付款人张某。').label,'材料内容')
for(const text of ['仅约定付款50万元。','将于下月付款。','甲方应付50万元。']){
  const s=describe(text)
  assert.equal(s.label,'付款安排线索')
  assert.equal(s.direction,'待核')
  assert.doesNotMatch(s.question,/实际履行/)
  const {label,question,direction,purpose}=read(text)
  assert.deepEqual({label,question,direction,purpose},s)
}
assert.equal(describe('约定付款50万元，实付45万元。').label,'约定与履行线索')
assert.equal(describe('我下周还款。').label,'付款承诺线索')
assert.equal(describe('我已支付45万元。').label,'付款陈述')
""")


def test_origin_scope_and_history():
    exercise("""
const line='下周归还借款。'
const f=context([line,line,'甲转述：下周归还借款。'])
f.refs[0].location={type:'audio',speaker:'说话人 1',start_ms:220,end_ms:390}
const suggestions=suggest(f,true)
assert.equal(suggestions.filter(h=>h.dimension==='MATERIAL').length,1)
assert.equal(suggestions.find(h=>h.dimension==='MATERIAL').relation,'转换')
assert.equal(suggestions.filter(h=>h.dimension==='INFORMATION').length,3)
assert.ok(suggestions.every(h=>h.missing && h.path && h.ids.length===2))
assert.ok(suggestions.every(h=>h.independent===undefined))
assert.equal(identity(suggestions[0]),identity({...suggestions[0],ids:[...suggestions[0].ids].reverse()}))
const msg=context(['付款','已收'])
msg.refs[0].location={type:'message',conversation:'A',message_id:'2'}
msg.refs[1].location={type:'message',conversation:'B',message_id:'2'}
assert.equal(suggest(msg,true).length,0)
msg.refs[1].location.conversation='A'
assert.equal(suggest(msg,true).length,2)
const separate=context([line,line])
assert.deepEqual(suggest(separate,true).map(h=>h.dimension),['INFORMATION'])
separate.data.items[1].sha256=separate.data.items[0].sha256
assert.equal(suggest(separate,true).length,2)
separate.uses.push({...separate.uses[0],id:'cloned'})
assert.equal(suggest(separate,true).length,2)
separate.uses[1].prop='another'
assert.equal(suggest(separate,true).length,0)
""")


def test_typed_differences_and_unrelated_transfers():
    exercise("""
const tag='交易编号A100，付款人张某，2026年2月1日'
const x=tag+'支付50万元。'
const y=tag+'支付450,000.00元。'
const f=context([x,y,tag.replace('A100','B200')+'支付60万元。'])
const rows=suggest(f)
assert.equal(rows.length,1)
assert.deepEqual(rows[0].ids,['use0','use1'])
assert.match(rows[0].message,/相差 50,000 元/)
assert.equal(pair(x,tag+'支付500000元。').length,0)
assert.equal(pair('支付50万元。','支付45万元。').length,0)
assert.equal(pair(x,tag+'支付45万美元。').length,0)
assert.equal(pair(x,tag+'支付45万元，利息1万元。').length,0)
assert.equal(pair(x,tag+'支付45万元，交易编号A101。').length,0)
for(const key of ['客户编号','合同编号','案卷编号','订单号','单号','编号']){
  assert.equal(pair(x.replace('交易编号',key),y.replace('交易编号',key)).length,0,key)
}
assert.equal(pair(x,y.replace('交易编号','回单编号')).length,0)
assert.equal(pair(x,y.replace('A100','A100/3')).length,0)
for(const prefix of ['-','负','− ','＋']){
  assert.equal(pair(x,tag+'支付'+prefix+'45万元。').length,0,prefix)
}
assert.match(pair(x,tag+'45万元。')[0].message,/暂不计算/)
assert.match(pair(x,tag+'约定支付45万元。')[0].message,/约定与履行口径不同/)
assert.match(pair(x,tag+'收到45万元。')[0].message,/暂不计算/)
assert.match(pair(x,tag+'他转述支付45万元。')[0].message,/暂不计算/)
const different=pair(x,y.replace('张某','李某').replace('2月','3月'))
assert.deepEqual(different.map(h=>h.kind),['主体','时间','金额'])
assert.match(different[2].message,/暂不计算/)
assert.equal(pair(x,x.replace('2026年2月1日','2026-02-01')).length,0)
for(const field of ['ref','prop','current','impact','version','content','access']){
 const stale=context([x,y])
 if(field==='ref') stale.uses[0].ref='unknown'
 if(field==='prop') stale.uses[0].prop='other'
 if(field==='current') stale.uses[0].current=false
 if(field==='impact') stale.uses[0].impact='已撤回'
 if(field==='version') stale.refs[0].file_version_id='expired'
 if(field==='content') stale.uses[0].quote+='不是原话'
 if(field==='access') stale.data.items.shift()
 assert.deepEqual(suggest(stale),[],field)
}
""")


def test_model_pairs_require_comparable_statements():
    exercise("""
function check(a,b,pairs=[['use1','use0']]){
  const {uses,refs,data}=context([a,b])
  return hints(uses,refs,data,false,pairs).filter(h=>h.kind==='陈述')
}
assert.equal(check('尚未支付货款','已支付货款').length,1)
assert.equal(check('承诺下周付款','已支付货款').length,1)
assert.equal(check('尚未支付货款','已支付货款',[]).length,0)
assert.equal(check('交易编号A100，尚未支付货款','交易编号B200，已支付货款').length,0)
assert.equal(check('已支付货款','已支付货款').length,0)
""")
