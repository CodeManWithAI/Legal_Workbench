# V0.5 材料复核和编排

在案件下使用原有登录、CSRF、Idempotency-Key 和 If-Match。解析详情补充 item_revision、source_revision、passages。每一段含 text、risks、boundary 与 parts。每个 part 对应原 unit 版本，start/end 是连读文字的 Unicode 字符半开区间。跨页建议和可调边界不会改变原始定位。eligible 只用于预览，服务端重新核验。已核定片段的 accepted_id 指向人工核定版本。units 保留初次解析原文，连读文字及区间采用采纳后的文字，合并原文与更正稿的风险。原核验入口已退回、待补或暂缓的片段返回 review_decision、blocked=true 和 eligible=false，须回到原入口继续核对。

## 单件批量核验并纳入

POST /api/v1/cases/{case_id}/organization/items/{id}/batch-reviews，If-Match 为当前收件修订。body 包含 run_id、file_version_id、source_revision、reason 和 selected 数组。每项只传原始 id 及 review.revision，不能跨文件、重复或夹带未经处理的疑点。需要当前原件读取权、核验权和已核来源。主办或获权协办可办理，助理继续使用原有建议入口。

返回 200，含材料 id、revision、item_revision、原单元到核定版本的 versions 映射及本次新增纳入 decisions。一次事务核定普通段、纳入既有核定段、保留旧有效范围，既有采纳不重复。校验失败整批回滚。无权 403 或 404，版本过期 412，争用或风险 409，格式错误 400 或 422。同一键同一请求在重新核权后可回查，改变请求须重新预览并换键。响应丢失先查现状。

## 分阶段续办

第一次决定不生成证据。以核定版本按序预填 groups，使用原 drafts、revisions 和 decisions。已有稿先续办，单组最多 100 个原单元，单稿最多 50 组。第二次决定时独立检查权限、纳入与最新稿。保存失败可从已纳入范围恢复。原单条采纳、补录、退回及旧引用回查均保留。

## EW-07 全案预编排

`POST /api/v1/cases/{case_id}/parsing/plan` 使用登录会话及 X-CSRF-Token，属于只读建议。传入 `{"scope":"case","items":[]}`，或用 selection 加非空、不重复的收件 ID，single 只传一个 ID。全案先过滤原件读取与 edit_split，显式越权返回 404，范围错误 422。按来源核对、当前文件与解析版本挑选，未覆盖说明在 gaps 内。服务器在模型处理前后复查范围及内容，发生变化返回 412。模型只用本机离线进程，无可用结果时继续本地规则。

响应包含 files（按收件索引的名称及 run_id、file_version_id、source_revision、revision）、groups（title、category、tags、summary、purpose、basis、model、refs）、gaps、versions。refs 保留原文、定位、原单元 id、复核 revision、item、risks、eligible 和已纳入版本 included。不得把解析单元 ID 当作核定引用。核验仍逐件调用 batch-reviews，依 versions 回执替换引用，成功后重新读取工作台。预览仅保存在当前页面。

原草稿 groups 新增可选 summary、purpose 字符串，各最多 500 字，随原有修订和正式条目保存。模型未改变核定、入账或确认权限。单稿 50 组、每组 100 处和单件核验 5000 处仍适用。

## EW-08 主办直接确认

`POST /api/v1/cases/{case_id}/organization/drafts/confirm` 接收 groups、可选 draft_id 和 reason。指定草稿时传 If-Match。沿用 CSRF 和 Idempotency-Key。仅限在任主办，相关材料须有编辑与确认资格。新编排和可编辑草稿均可直接确认。空说明仅记录直接确认动作。已提交待确认稿仍走 decisions，保留退回与依据要求。

在一个事务中生成提交与确认两个修订及正式引用，返回 200、id、revision 和 entries。版本失效返回 412，未纳入返回 409，越权拒绝，失败不留中间草稿。相同幂等键重试返回原回执。

## EW-09 全案事实账本

- `POST /api/v1/cases/{case_id}/organization/facts/generate`，请求体为空对象。仅在任主办，服务端复核 verify_fact、正式条目、原件与引用。服务端两次核对同案未使用的引用及内容，事务外进行离线主题匹配。范围变化返回 412。单次事务生成命题、未核验用途与非生效事实，返回 200 和 id（首个命题或空串）、generated（新增数）、evaluated（模型处理数）、model_groups（采用模型主题数）、covered（已有关联用途的原文数）。不返回模型原始输出，不对外发送原文。重复使用幂等键重放回执，新键只处理未使用引用。
- `POST /api/v1/cases/{case_id}/organization/facts/manual`，主办提供 question、statement、ref，可附 amount（元）、subject、event。原文取服务端版本，返回 201 及命题 id。用于单独录入，允许同一原文支持多个问题。保留原命题下的补充依据与录入候选。
- `POST /api/v1/cases/{case_id}/organization/search` 传 `{"view":"workspace"}` 时返回 version 和 fact_checks。在任主办可看到每个当前事实 ID 对应的排除原因，空字符串表示可批量确认。其他成员收到空映射。
- `POST /api/v1/cases/{case_id}/organization/facts/confirm-all` 仅限有 verify_fact 权限的在任主办。提供工作区 version、非空 facts 数组（每项为 id 和整数 revision）、共同 reason、scope（均为 1 至 500 字）及显式 verify_uses=true。沿用 CSRF 和幂等键。仅确认所选已保存版本，每个命题限一条，服务端复核原件、用途、方向和每条事实的权限。每条最多 100 个用途，整批无 100 条事实限制。
- 批量决定同一事务保存，每条沿用单条确认的用途核验、版本与复核记录。版本变化返回 412，任一项失败整批回滚。成功返回 200 和 id（首个新事实版本）、ids（全部新事实版本）与 confirmed（确认数），相同幂等键和内容可重放回执。
- 原事实 decisions 增加可选 verify_uses 布尔值。仅主办在新路径命题上确认时显式勾选才可同时核验选中的待核原文用途。校验选中依据和关联版本，保留用途修订、理由、适用范围及事实决定。无正向依据不可确认。驳回不视为核验。沿用现有 CSRF、幂等键、版本和权限检查。

## EW-10

- `POST /api/v1/cases/{case_id}/organization/search` 的工作区响应增加 conflict_facts，列出可核查的当前事实版本 ID。须有原件读取和 resolve_conflict 权限，按命题与每条事实所涉材料完整校验。
- `POST /api/v1/cases/{case_id}/organization/facts/check-conflicts` 传工作区 version 和 CSRF。至少两条事实，服务器选择范围。推理前后核权验版，变化返回 412 或权限错误。省略 mode 时保留同步路径，返回 count、comparisons、model、truncated、pairs。每对含两个事实版本 facts、差异类型 kinds 和比较理由 basis。model 为空表示只完成规则核查。同步请求头 Accept 为 application/x-ndjson 时返回 compare、group、verify 阶段和 done、total，末行为 status 及 result，以末行状态为准。
- 工作台发起时传 mode=start，立即返回 200 与运行状态。相同成员在同一案件和核查范围内重复发起会接续正在执行的任务。mode=recover 仅在最近 24 小时本人同一版本工作区的旧版成功审计可匹配时补算，已有缓存时直接读取。核查不会生成律师决定。
- `POST /api/v1/cases/{case_id}/organization/facts/conflict-status` 传 version 和 CSRF，复核权限后取回 state（idle、recoverable、running、done、stale 或 failed）。运行状态含 id、started、restoring、stage、done 和 total。prepare 为核权，compare 按模型编码条数计，group 按事实对数计，verify 复核快照。完成后含 finished 和 report。时间为 Unix 秒。本地加密缓存不含正文，运行进度 5 分钟未更新过期，完成清单保留 6 小时。
- `POST /api/v1/cases/{case_id}/organization/facts/conflict-decisions` 传 version、facts、kinds、decision、reason、scope。决定可为待核查、仍存在争议、已有解释、排除冲突或律师已处理。理由和范围各 1 至 500 字。提供 CSRF、Idempotency-Key、If-Match（首次为双引号包围的 0，后续为当前记录版本）。按两个事实版本去重，保存时绑定双方事实与用途。返回 id 和 revision。仅有权律师可见和修改对应处理历史，不能通过单命题决定接口修改全案记录。

- POST /cases/{case_id}/organization/propositions/{id}/check-conflicts 携带 CSRF、命题 If-Match 和 uses 数组（2 至 100 个当前依据 ID，至少两处不同引用）。只读核查，要求同案原件读取和全部所涉材料的 edit_split 或 resolve_conflict。返回 model、count、truncated 与 pairs（依据 ID 对）。model 为空表示语义模型无结果，禁止作为无冲突结论。仅律师处理接口可作出决定。
- GET /cases/{case_id}/parsing/usage 仅供主办，按可见运行返回 items、local_only 和 actual_cost。外部费用仅覆盖本地解析，隔离测试费用沿用 ai-usage。

## EW-11 阅读分段、目录与正式依据

解析详情沿用 `passages`。按同一运行的原单元顺序处理。文档先核对版面、行序、条款及表格边界。音视频要求同一已区分的说话人与轨道，区间无交叠、缺失，间隔不超过 2500 毫秒。超过 1200 毫秒时只在续句线索明确时接读。中文规则识别条件、否定、转述、金额单位和明确的转题用语。消息、交易、跨栏和不同单元格分开。模型停用时仍可手工核对。

在「解析与复核」展开「查看整理明细」，逐处点击原文核对高亮或回听。用「从此拆开」、与上段连读或「还原段落」调整本次阅读，核定和纳入仍须独立操作。目录遇到明确的下一事项另起建议组，摘要优先摘取含关键字的连续原话。在草稿中调整分组和顺序后再确认。单个原文单元内的多个事项仍需人工核对，系统不构造新的定位或逐字时间。

生成事实时按条目内正式引用的顺序复查对应运行的完整阅读段，只有同一收件、文件版本和运行的完整核定上下文才能一起分类。原话分属多处时，候选逐一绑定每处引用。部分已使用、缺失或错序的依据仅标为「上下文待核」，不填金额，不能据此认定履行。手工标注无解析运行时按单处核对。超过 900 字的候选先按完整原文分类，再截取展示，完整依据仍可回查。操作和实测限制见[分材料试用记录](../../tests/reports/evidence-continuity.md)。

## 目录建议进度

`POST /parsing/plan` 在首次核权后支持可选的 `Accept: application/x-ndjson`。原始请求体及默认 JSON 响应不变。初次拒绝仍返回 HTTP 错误。流的进度行为 `{ "stage":"compare", "done":0, "total":37 }`，compare 为本地比较组数，group 为归并阶段，verify 为最终复查的文件数。快速阶段可能合并。末行 `{ "status":200, "result":{ "request_id":"…", "data":{} } }` 包含最终 HTTP 语义及原响应，客户端必须处理非 200 和中途断开，不保存未完成建议。
