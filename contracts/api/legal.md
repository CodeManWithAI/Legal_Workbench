# 法律检索与赠分核对

案件接口前缀为 `/api/v1/cases/{case_id}/legal`。路由清单见 [legal.json](legal.json)。每次操作重查当前会话、律所、在任主办和办理状态。POST 另需 CSRF 及 UUID 格式的 Idempotency-Key。前端不提交法宝令牌、服务地址或工具名。

## 操作与结果

| 方法与路径 | 输入 | 返回与外部访问 |
|---|---|---|
| GET /status | 无 | 配置状态、受控主题与地域、本人当前案件最近 50 条记录，优先列出冻结项，以及公开引用。无外部访问 |
| POST /balance | `{}` | 明确点击时调用一次 `get_points_balance`，返回 total 和说明。异常时金额为 null |
| POST /prices | `{}` | 明确点击时调用一次 `list_entitlements`，返回 rates 和说明。law 和 case 各含 enabled 和 points，未知时省略该项。仅为查询当时单价，不锁价 |
| POST /preview | 下方六个字段 | 返回 id、query、tool、arguments、limit、price、available、gift_expires_at、expires_at、state、reason、can_send。本地预览有效期五分钟，未知值为 null |
| POST /cancel | preview_id | 取消尚未确认的预览。已发请求不能通过取消来撤销外部消耗 |
| POST /confirm | 原六个字段、preview_id、confirmed 为 true | 校验身份、会话、案件版本、参数摘要和报价，预留提交后再复查。每次确认至多发送一次 |
| GET /receipts/{id} | 路径中的请求号 | 仅返回本人请求的状态与扣分信息。历史记录不重放在线题录 |
| POST /citations | [公开引用契约](legal-citations.md) | 追加人工登记的官方来源定位与核验记录，不调用法宝 |

```json
{
  "kind": "law",
  "topic": "民间借贷，借据金额与实际交付不一致",
  "region": "全国",
  "as_of": "2025-01-01",
  "level": "L1",
  "limit": 1
}
```

kind 仅限 law、case。topic 与 region 必须出自 /status，as_of 必须为不晚于当天的日期，limit 为 1 至 10000 的整数。示例上限不代表平台价格。只向关键词工具提交白名单主题生成的 fulltext。类案可附省级地域。时点与法规地域留在本地供律师核对。未分级、附加字段或自由文本被拒绝。

## 回执与对账

- price 表示预览报价，held 表示仍预留的积分，spent 为已核实的实际扣减。spent 为 null 时不得按零积分结算。预览与回执不写入人民币账本。
- 案件审计仅保留摘要、编号及必要操作信息，外部题录仅在本次获权响应中展示。重复确认、刷新、重启、查询回执均不补发。
- 遇到「待对账」，记录请求号、工具、时间与预留，暂停重复查询。主办在法宝控制台逐笔核对。汇总用量、总余额差或仅有 JSON-RPC 编号均无法证明扣款来源。
- 当前无可核实逐笔来源的供应商接口。保留预留，不开放手填实扣、直接改账或自动释放。内部结算逻辑仅在隔离测试使用可关联请求、交易号唯一、购买积分与现金为零且赠分未超预留的合成回执验证。
- [平台能力表](pkulaw-capabilities.md)列出接入条件。当前真实环境未接入可验证的赠分限定与锁价凭证，余额和单价查询不会启用计分检索。
