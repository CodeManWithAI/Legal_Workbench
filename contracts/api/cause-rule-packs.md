# 案由和律所规则版本

## 能力与访问

沿用 /api/v1、会话、CSRF 和业务响应。GET /case-options 对有建案资格的日常用户提供 cause_catalog.causes（类型到编号及名称）和 templates。v21 另有 packs（本所可用版本，包括核查内容）和 stamp（当前有效目录指纹）。律所管理员仅在 v21 收到 pack_admin。独立演练不参与。编号依据[最高人民法院修正目录](https://www.court.gov.cn/fabu/xiangqing/484231.html)选取，点号区分子项，五类分组是产品导航。

## 案件写入和读取

POST /cases 和 PATCH /cases/{id} 沿用 Idempotency-Key，更新须 If-Match。cause 为空表示待定。只传名称保留为候选，旧文本不会隐式确认。建案指定他人主办时不得代确认。确认时增加下列字段，stamp 使用最近一次预览返回值。

```json
{"case_type":"民间借贷","cause":"民间借贷纠纷","confirm_cause":{"code":"108.3","stamp":"从案由目录取得"}}
```

服务端按本所和代码重新匹配全部有效包。类型变化未带案由时清空。更换案由未确认时回到基础模板。未改变案由的普通编辑保持原绑定。同案显式再次确认可以换版。有效集合变化返回 412，重新读取并让主办核实。400 表示组合或字段错误，403 表示无授权，非成员返回 404。写入和审计同一事务，重试前重新核权。

GET /cases/{id} 仅向办理中案件的在任主办返回 rules。history 倒序保存操作者、时间、旧案由、快照标识、模板、编号及已绑定完整内容。impact 统计当前任期要件、要件关联补证、论证运行和策略版本。按整案保守提示，数据仅供核对，不代表已执行重算。矩阵建议带版本来源，保存时服务端记录当前快照。快照变更后旧行投影为 STALE，重新编辑和判断后才能继续。发布或停用本身不改写案件。

## 管理员接口

GET /rule-packs 返回 items、builtins、history、causes 和 today。每个包包含 id、revision、status、active、live、pending、draft。revision 是按包递增的写入序号，version 是正式内容版本号。

POST /rule-packs 使用 Idempotency-Key（UUID）、If-Match（双引号包围的 revision，新包为 0）、X-CSRF-Token 和请求体。请求体含 id（包 UUID）与 action。仅 save 提供 content，必填 name、causes（非空且不重复的编号数组）、effective（北京时间日期）、relation、issue、element、burden、defense、evidence、skills 和 tasks。服务端生成版本号，不接受脚本执行请求。

| 动作 | 前置条件与结果 |
| --- | --- |
| save | 新建、保存草稿或由已发布内容建立下一版。有待生效版本时不能新增草稿 |
| submit / approve / publish | 草稿依次进入审核中、待发布和已发布。未来日期保留原生效版至到期 |
| return | 从审核中或待发布退回草稿 |
| disable / enable | 停止或恢复新匹配，不删除历史，也不修改已绑定案件 |

管理员操作仅限本所，每次追加 actor、时刻、请求摘要和完整内容。当前单管理员演示环境分步审核，未强制经办和审核为不同人员。越权 403，未知对象 404，跳步或同号不同内容 409，过期版本 412。同号同文成功重放返回原 id 和 revision。
