# 法律检索 · 公开原文核验

本功能在案内登记律师另行找到的公开法源。MCP 返回的在线资料不能直接导入。手工登记不调用供应商，不计积分，不写本案事实、证据包或批准稿。只有确认允许留存且能独立回到公开原文时才能核验。

## 读取和登记

- `GET /api/v1/cases/{case_id}/legal/status` 返回当前主办在此案内的 `citations` 列表，保留所有版本。
- `POST /api/v1/cases/{case_id}/legal/citations` 使用当前会话、CSRF 和独立的 `Idempotency-Key`。成功时返回一条记录。服务端重新核对律所、案件及当次在任主办。交接后旧记录不转授权给新主办。

请求是扁平 JSON 对象。日期写为 YYYY-MM-DD。未确定的可选字段省略或填空串。禁止额外字段、全文、凭据和未经许可的转载。控制台网页、第三方链接和仅限在线查看的资料不能作为这里的官方原文地址。

| 字段 | 要求 |
| --- | --- |
| kind | 必填。law 代表法规或司法解释，case 代表类案 |
| title、region、as_of | 必填。标题限 160 字，地域限 64 字，时点为待核查日期 |
| retain | 必须明确为 true，声明允许登记所列公开法源元数据 |
| authority、number、locator | 发布机关或法院、文号或案号、条款或裁判段落位置。各限 120 字 |
| version、published、url | 版本限 80 字。公布或裁判日期。原文链接限 1024 字 |
| effective、expires、conditions | 仅法规使用。生效日、失效日、适用条件。条件限 240 字。无已知失效日可留空 |
| similarity、difference | 仅类案使用。相似点、关键差异各限 240 字，类案观点仅作参考 |
| conflict | 发现来源或版本冲突时为 true |
| verified | 主办已逐项核对官方原文、时点版本和适用范围后才可声明 true。仅提交此值不会绕过服务端校验 |
| previous_id | 更新时填同案、同主办、同类型的当前版本标识，不得覆盖旧记录 |

## 回查与核验规则

从条目打开官方原文，同时核对 `locator`、版本和日期。地址只允许 HTTPS 和以下精确主机名，且须有原文路径。

- www.gov.cn、gov.cn、www.moj.gov.cn
- npc.gov.cn、www.npc.gov.cn、flk.npc.gov.cn
- www.court.gov.cn、court.gov.cn、wenshu.court.gov.cn、rmfyalk.court.gov.cn、gongbao.court.gov.cn
- spp.gov.cn、www.spp.gov.cn

不接受用户名、端口、转发地址或令牌。仅允许路径及普通定位参数 id、docId、gid、index、articleId 和简单锚点。地址格式不支持时可留空暂记待核。服务端不抓取页面，不自动认定链接可用或法律适用。页面变更、原文不可定位时应更新为待核并重新查证。

核验需要共同字段完整且类型专属字段完整，失效日可空。公布或裁判日须不晚于查证时点。法规采用生效日包含、失效日不包含的区间，先后关系异常时转人工核对。指定历史版本缺失时记录缺口，不替代为现行版本。遇到主动标记的冲突，或同一地域、时点、标题或案号及定位的在用版本不一致时，禁止作为已核引用。

修改内容会追加一版待核记录。重新打开官方原文，对照无误后，以新版本的 id 作为 previous_id，保持定位信息不变，重新勾选核验声明。旧版本标记「已替代」，保留核验历史。过期版本更新返回 409，跨案或不可见版本返回 404。

## 返回值

除公开定位信息外，返回 id、chain_id、revision、previous_id、current、state、issues、reviewer、verified_at 和 approved。state 为待核、已核验或已替代，issues 提示缺失或冲突原因。reviewer 和 verified_at 来自已成功核验的服务端记录。下游只可使用重新鉴权后的当前列表中 approved 为 true 的记录，不能信任旧缓存或客户端提交的状态。该标志仅代表法源核验通过，报告仍需单独审批。
