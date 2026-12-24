# V0.9 同案策略比较

基础路径为 `/api/v1/cases/{case_id}/organization/arguments/runs/{id}/strategy`。要求 v20、论证及策略开关、当前主办任期、原件可见、同案正式运行、最新有效独审及批准或保留争议决定。所有写入复验这些条件。演练和失权链接不返回正文。

| 方法和相对路径 | 请求 | 结果 |
| --- | --- | --- |
| GET | 无 | 返回 basis、revision（空记录为 1）、scope、risks、effect、uncovered、sources、items、versions、events |
| POST /preview | basis、draft | 返回原范围及各路径 checks，含 blocked、time、cost、counter_missing。只写访问审计 |
| POST /versions | basis、draft、reason、confirmed 为 true | 201，追加版本、正反引用和决定。依据改变后须重新确认 |
| POST /decisions | basis、version_id、action、reason | 200，选择 select 须带 path，退回 return 和暂缓 defer 不带路径。补件 flag 须带 path 和同案已核 item_id |

POST 使用工作台 CSRF 和带双引号的 If-Match 修订号。写操作另带 Idempotency-Key。相同请求重试返回原 id、version_id 和 revision。同键异文 409，旧版本 412，未满足选择条件 409，引用非法 422。修订号随每次决定递增，版本号仅在新建、修改和复查时递增。服务端根据当前论证快照验证每条来源别名，正文不进入审计。

## 单路径预览示例

用 GET 返回的 basis 和本次来源别名替换示例标识。确认目标与确认保存分开。每案每个争点及代理立场下可登记 1 至 12 名委托人、1 至 6 条路径，名称须唯一。conflicts 填写尚未满足约束的委托人名称，missing 是阻断选择的关键缺口。费用及时间缺少估算依据时显示未知。

```json
{
  "basis": "当前依据摘要",
  "draft": {
    "clients": [
      {"name":"委托甲","goal":"核清款项归属","limits":"一个月内","preference":"先协商","confirmed":true}
    ],
    "paths": [
      {"key":"main","name":"核对付款指示","premise":"须有付款对应关系","support":["E01"],"counter":["E02"],
       "risks":"第三方身份待查","steps":"核对回单后征询委托人","owner":"主办","time":"","cost":"","estimate":"",
       "switch":"收款人不予确认时转补证","fallback":"保留争议","missing":"付款指示","conflicts":[]}
    ]
  }
}
```

历史按原任期核权。引用按标识、版本及内容比对，不复用失效同号别名。新收件仅提示筛选，关联后只标记指定路径。旧决定保留，待复核路径不能再次选定。变更引用或补件后须基于重新决定的正式论证确认新版本。接口不启动模型、审批、派单或外部提交。
