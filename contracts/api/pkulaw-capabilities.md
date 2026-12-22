# 北大法宝 MCP 公开能力核对

核对日期为 2026-12-22。依据公开文档、发行包及[本人终端余额与查价核对记录](../../tests/reports/legal-research.md)。真实账户已完成本机绑定，`get_points_balance` 成功返回总积分。法规和类案仅完成离线适配测试，未核实实际扣分。**计分检索保持关闭**，人工检索与经许可的公开引用可独立进行。

## 接入、费用与使用范围

|核对项|官方依据与已知能力|使用边界与待核实项|
|---|---|---|
|个人接入|[接入指南](https://mcp.pkulaw.com/docs?doc=mcp-integration)支持自定义 MCP、CLI 使用同一 Token 与计费体系。[官方 CLI](https://www.npmjs.com/package/@pkulaw/mcp-cli/v/0.4.1)说明支持脚本调用。|开通者本人授权、工作台内应用集成和展示范围须单独核实。单人开通不能推定允许同事共享账户或结果。|
|余额与开通|[CLI 0.4.1](https://registry.npmjs.org/@pkulaw/mcp-cli/-/mcp-cli-0.4.1.tgz) 的 README 第 10 节和 `dist/config/servers.json` 将查询余额、开通和使用记录列为 0 积分。|[聚合服务文档](https://mcp.pkulaw.com/docs?doc=39a7678a-9417-4c58-b971-710a793b2f00)逐项确认免费。仅按本人选择调用 `get_points_balance` 或 `list_entitlements`，空参数。不查其他账户，不自动查价、查消费明细或签到。|
|工具价格及上限|[积分与账单 FAQ](https://mcp.pkulaw.com/docs?doc=faq) 说明按服务成功调用次数计分。重复成功每次收费，连接、查看工具列表与明确失败免费。`list_entitlements` 可查询服务开通状态和调用积分快照。[法规关键词](https://mcp.pkulaw.com/apis/1948588494288982016)与[案例关键词](https://mcp.pkulaw.com/apis/1953322019781218304)分别定义分页参数。|本人终端查价确认两项关键词服务均已开通，各为 25 分/次。该读数仅代表查询时点。最高扣分、锁价有效期、成功但零命中时的实际账单仍未核实。分页上限和本地预算不能证明平台扣费上限。|
|赠分到期|[成长中心](https://mcp.pkulaw.com/growth#invite)说明打卡积分当日 24 时失效，按北京时间计算。好友注册绑定后双方获得邀请奖励。活动积分可用于 MCP 服务。|[FAQ](https://mcp.pkulaw.com/docs?doc=faq) 另载明新注册赠送 10000 积分，实际以账户到账为准。邀请奖励和注册赠分的具体有效期、分批余额、消费顺序须按账户与当期规则核实。无依据将打卡时限套用到邀请奖励。|
|仅赠分、零现金|[成长中心](https://mcp.pkulaw.com/growth#invite)说明活动奖励限平台内使用。[FAQ](https://mcp.pkulaw.com/docs?doc=faq) 说明采用预充值，积分不足时无法继续调用。聚合服务另有团队成员上限不足错误码。|未查到逐次强制只扣赠分、禁用透支及购买积分或现金兜底的可验证机制。总余额、截图、手填价格都无法证明这些条件。|
|回执与对账|`get_points_usage` 按北京时间汇总近 1–30 天的实扣及次数。逐笔明细需到控制台查看，[FAQ](https://mcp.pkulaw.com/docs?doc=faq) 区分充值、赠送、消耗、退还与过期。|尚未核实可关联单次请求的交易号、赠分与购买积分明细或幂等保障。JSON-RPC 请求号仅用于匹配响应。未确认平台处理结果的超时和零命中均不能推定免费。|
|法规版本|[沿革服务](https://mcp.pkulaw.com/docs?doc=1a07e837-f3ec-4355-a166-578aca718e9c)及 CLI 第 11 节列出版本查询与法条沿革工具。|本次不调用沿革、原文或核验工具。历史覆盖、本人开通范围、额外费用未知。候选结果缺失失效日期时不能推定指定日有效。|
|链接及留存|两份关键词工具文档提供 `citation.url` 示例。|未核实许可前只做离线验证。不得由示例链接推定可下载、缓存、转授、全文入库、向量化或长期留存。真实展示、题录留存、引用和导出须逐项核准。|

`get_points_balance` 的 `expiring_window_days` 默认为 30，允许 1–365，文档列出可用积分、窗口内即将过期积分、最近过期日和账户状态。冻结、关闭或状态未知均不能授权检索。`balance` 对单一非负整数字段试读总量。发行包测试样例出现 `availablePoints`、`balance`，兼容拼写 `available_points` 尚未证实。三者均无可据以核账的公开稳定契约。冲突、格式异常或未知响应返回空对象，任何读数均不得解除仅赠分限制。

## 传输和返回值

外层校验本人、案件、公开主题、赠分保障和逐次确认后才可提交检索。[接入指南的自定义 MCP](https://mcp.pkulaw.com/docs?doc=mcp-integration) 使用 `pkulaw-search`，明确保留完整聚合地址 `https://apim-gateway.pkulaw.com/mcp-law-agg/mcp` 和 Streamable HTTP。下列工具均见[法律智能检索工具清单](https://mcp.pkulaw.com/docs?doc=39a7678a-9417-4c58-b971-710a793b2f00)。检索均使用平台默认的首 10 条。

|服务|POST 路径|工具|允许参数|
|---|---|---|---|
|法规关键词| `/mcp-law-agg/mcp` | `search_laws_by_keyword` | `fulltext`，公开关键词最长 80 字 |
|类案关键词| `/mcp-law-agg/mcp` | `search_cases_by_keyword` | `fulltext`，公开关键词最长 40 字 |
|本人余额| `/mcp-law-agg/mcp` | `get_points_balance` | `{}` |
|本人服务与单价| `/mcp-law-agg/mcp` | `list_entitlements` | `{}` |

[聚合工具说明](https://mcp.pkulaw.com/docs?doc=39a7678a-9417-4c58-b971-710a793b2f00)使用 `server_id` 标识服务。查价不附加分类或关键词，不只筛已开启服务。空列表单独提示。为兼容[公开的结构示例](https://openany.si/pkulaw/pkulaw-query-points-balance-list-entitlements/)，对 `items` 中两项关键词服务同时支持下划线与驼峰字段名。识别 `server_id/serverId`、`turned_on/turnedOn` 和 `points_per_call/pointsPerCall`。每对字段仅允许一种拼写，另需明确的布尔值 `enabled` 和非负整数单价。重复或字段不完整时显示未核实。只请求官方端点，不使用示例价格。两种结构均有离线用例。修正后本人终端已成功解析真实查价结果，未保留原始响应，无法据此判断实际采用的字段拼写。

参照 CLI 的 `dist/services/mcpService.js`，采用 Bearer 请求头和 JSON-RPC 2.0 的 `tools/call`。每次只发一条请求，不自动发现工具、翻页、重试、跟随重定向或切换服务。响应为 JSON 或 SSE，仅接收与当前请求编号相符的结果。优先读 `result.structuredContent`，兼容单一 JSON 文本块。忽略工具建议、正文、摘要、当事人和裁判段落，禁止将返回文本作为操作指令。

- 采用 `total_count`、`items` 和 `has_more` 判断命中。明确零条且无后页才算空结果。有后页、链接缺失、题录丢弃或本地截断时标为部分结果。401、403 或安全拦截 900805 为无权，429 或额度不足 900001、900002 为受限。超时、网关异常、重定向、超长响应和无法识别的格式均不当作空结果。
- 法规保留标题、发文字号、施行日期。公布日期、发布机关与条号仅在响应明确提供时读取。案例保留标题、案号、法院、审结日期。链接仅取 `citation.url` 中允许的法宝 HTTPS 原文地址，若有 `gid` 必须匹配。序号沿用原列表顺序。
- `tests/test_legal_transport.py` 隔离替换 HTTPS 连接，覆盖协议、拒绝额外参数、响应脱敏、各类失败和无二次调用。公开问题的真实检索、计费及回执核验仍属于 OpenSpec 3.3。
