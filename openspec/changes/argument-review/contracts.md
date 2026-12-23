# V0.8 数据库与接口契约草案

本文保留整体设计，包含后续扩展。当前已实施的路径和严格字段以[日常论证](../../../contracts/api/arguments.md)、[角色校验](../../../contracts/api/argument-roles.md)和[主办复核](../../../contracts/api/argument-decisions.md)为准。现有 [V0.7 契约](../../../contracts/api/case-reasoning.md)保持兼容。

## 迁移与兼容

- 日常分支 `v14_legal → v16_mining → v17_fact_link → v18_reasoning → v19_argument_review`。显式指定目标，拒绝存在 `agent_flow` 的 v15 演练库。不同阶段在同一设计下通过能力开关启用，未启用的模式无入口且直连拒绝。v18 客户端和保留 v18 的库继续操作原矩阵。
- 扩展 `ai_run.run_purpose`，原 SAMPLE 必有 sample，PARSING 保持空；新增 ARGUMENT、PRACTICE 均要求 sample 为空。复用 (id,purpose) 与同案复合键。新用途专用派发器只受理本用途，保留原样本查询条件。排查 AI 列表、取消、恢复、清理、用量、健康诊断的用途过滤，避免通过旧路由绕开权限。新增用途不得让演练表、样本 worker 或旧解析消费者看到案卷。
- 使用已有 `work_unit/work_input/work_attempt/work_result` 表示步骤依赖与尝试，独立用途选择器、队列绑定与工作进程；沿用 `execution_binding/invocation_log/budget_account/budget_hold/usage_entry`。队列只传工作编号、用途、代次和短期票据，不携带原文。状态、受理回执、审计、待派发事件同事务提交；事务外调用网关。按行锁领取、租约与代次回写，每一步最多一个有效结果。未派发的可选步骤明确跳过，不调高成功数。
- 升级前停写，检查在途及待核，受限备份配置、数据库、原件版本，在恢复副本比较原表数据摘要及原件版本和哈希。演练拒绝混装、重复升级、默认启动、最小权限、断电后恢复和旧入口回归。正式升级另行确认，默认不开功能、无历史补跑。停用先关闭新受理和外发，排空、核账再关执行器，保留可读历史和账本。不向有记录的库做物理降级。

## 数据关系

下表为逻辑新增表。共用 UUID 主键、firm_id、case_id、created_at、UNIQUE(firm_id,case_id,id) 和同案复合外键；所有成员键引用 case_member 任期。子记录同时受父运行约束，不能将同案不同运行的段落、票据或审查拼接。时间用 timestamptz，金额 numeric(20,6)，计数非负，正文在受限业务记录内。只允许更新运行状态、修订号及租约，意见、快照、事件和决定只追加。

| 表 | 关键字段与约束 |
|---|---|
| argument_snapshot | owner_id、issue_key、代理方、相对方、诉请、争点、cutoff、适用时点、范围及排除理由、必查清单、摘要、上一快照。issue_key 为主办明确分组生成的稳定编号，不按文字相等归并 |
| argument_source | snapshot_id、alias、类型、内容版本、文件版本、定位、文本摘要、分级、用途、核实人。按类型只选一个同案锚点，分别外键至 reasoning_version、fact_version、content_unit_version 或 legal_citation。实际主张同时记说话人与人工核验记录。UNIQUE(snapshot_id,alias)，对各锚点建反查索引 |
| argument_plan | snapshot_id、owner_id、mode、允许工具及模型配置版本、轮数时限、输入上界、费率版本、quote、plan_digest、expires_at。不可变，重复预检不收费，不存模型密钥 |
| argument_run | plan_id UNIQUE、snapshot_id、ai_run_id UNIQUE、purpose、owner_id、parent_run_id、mode、state、revision、round、deadline、stop_reason、coverage。约束 mode 与用途一致；同一任期、争点、模式最多一个非终态运行。历史按案件、任期和创建时间查询 |
| argument_step | run_id、work_unit_id、skill、phase、round、context_digest、prompt_version、模板与工具版本、执行位置和实际组件、已接受结果。UNIQUE(run_id,phase,round)，attempt 与物理调用由既有表记录 |
| argument_consent | run_id、step_id、owner_id、用途、发送清单摘要、组件与费率版本、限额、批准或撤销、有效期、调用键。授权不跨步骤复用，撤销追加事件。只保存批准所需信息 |
| argument_part | run_id、step_id、stable_key、revision、previous_id、kind、target_part_id、author、文本、依据类型、严重度、触发缺口、条件和未覆盖说明。UNIQUE(run_id,stable_key,revision)，质疑必须指向本轮目标，回应必须指向该条质疑 |
| argument_ref | part_id、source_id、snapshot_id、定位范围、方向、原文摘要和校验结果。同快照外键；按 source_id 反查段落，重复引用去重。禁止把模拟段落作为证据来源 |
| argument_check | run_id、review_set、独立预读结果、双方版本集合摘要、维度、状态、理由、影响、修复建议。UNIQUE(run_id,review_set,维度)，固定七维，每组预置未执行，结果按新组追加。argument_check_part 关联受影响段落，缺段落须给原因 |
| argument_issue | run_id、check_id、risk_key、revision、严重程度、影响范围、处理状态、前版、经办人和理由。按争点、要件、理由、交易对象去重，单条可关联多处引用和多种动作 |
| argument_action | issue_id、action_key、类别、目标要件或事实或法源或段落、可选 task_id、接收人、理由、回执。UNIQUE(issue_id,action_key)，补证任务同案唯一。非补证类先定位再由原模块确认结果，不捏造已办回执 |
| argument_decision | run_id、review_set、目标类型和版本、actor_id、处置、理由、适用范围、剩余风险、策略影响及前次决定。主办决定与模型结果分开，按目标和版本防重复批准 |
| argument_event | run_id、seq、动作、状态、原因、操作者、前后版本、请求号。UNIQUE(run_id,seq)。case_audit 同步追加授权依据及结果，禁止记录敏感正文、密钥及完整意见 |
| hearing_session / hearing_turn | session 关联一个 PRACTICE 运行及可选已获准的来源问题；turn 保存场次、顺序、角色、问答类型、关联问题、材料索引、修订前版和复盘意见。UNIQUE(session_id,seq)，复用引用校验，严禁绑定正式任务或批准决定 |

**必要索引与失效**　用来源版本 → 快照 → 引用 → 段落 → 审查组 → 决定反查；读写时同步重验，不依赖异步通知。引用内容摘要包括要件字段、事实及来源版本、确认状态与判断理由，不含纯派单改变的修订号。只派单则仍保留内容版本作为来源，写入校验当前修订号。撤回、驳回、更正、授权变化立即阻止旧版沿用。旧版仅在现有权限内回看，不展示已不可见引文。新材料未判断影响前列为待筛选，不自动撤销律师工作决定。

## 运行与权限

- 角色由服务端鉴权。仅同所、在办、有效且为当前主办、本任期 owner 的用户可读写。演练另核用途许可。助理只经原任务接口读取获授权内容。跨案或旧任期隐藏记录是否存在。后台按任务、版本、阶段、工具、范围及时限领取临时权限。
- 计划不是运行。受理后 QUEUED → RUNNING → AWAITING_REVIEW（等待律师）→ APPROVED 或 RESERVED（保留争议底稿）。BLOCKED 保存断点和未覆盖；PAUSED 可在原时限内恢复；WAITING_CONSENT 为逐次外发核准；PENDING_COST 等待核账，不得重投；CANCELLED、FAILED 终止。STALE 覆盖显示失效，保留旧决定及原状态。暂停不重置时钟。费用状态独立，取消、失效也要核账。
- PRACTICE 支持 WAITING_USER 等待律师发言，结束选择复盘后进入 REVIEWED 或留未完成记录 ENDED，绝不能批准。审查中断或超时标未复盘。主动取消立即停发，结束并申请复盘须明确选择且额度允许。新场次重新授权。
- 修订不覆写旧稿，生成新的人工段落版本并将旧审查标为历史。新一轮独审或补证后重算必须重新预检并链接 parent_run_id。跨版本比较分别核权。审核决定必须引用唯一完整 review_set；缺失、过期或有硬阻断时不能批准。

## API 草案

根路径 `/api/v1/cases/{case_id}/organization/arguments`，下表 R 表示 `/runs/{run_id}`。沿用同源会话、X-CSRF-Token、no-store、request_id 和 data/error 信封。所有写入使用 UUID Idempotency-Key，修改已有对象另传 If-Match 双引号包裹的运行修订号。启动使用计划摘要。列表权限过滤后分页，默认 20、最大 100，返回 items、next_cursor、total。轮询不延长会话。拒绝多余字段及客户端指定 owner、律所、系统状态、价格和模型地址。

| 方法与相对路径 | 必要输入与结果 |
|---|---|
| GET /options | 返回可用模式、本人有效矩阵行与修订、来源编号、核验状态、可用模型配置、限制与缺项。未升级不注册入口 |
| POST /plans | 见样例。201 返回 plan_id、snapshot_id、digest、expires_at、quote、各步上界、材料及未覆盖、阻断项与 can_start。主办选择合并/排除须列理由。预检只读原业务，不发模型请求 |
| POST /runs | plan_id、digest、confirmed=true。服务端重建摘要并检查有效期、权限和预占，202 返回运行回执。同一计划不同键重复启动拒绝 |
| GET /runs 与 GET R | 前者按 issue_key、mode、state 查历史，后者返回运行版本、步骤、实际主张、双方稿、回应、审查组、问题、费用摘要、未覆盖、允许动作和阻断原因。支持 after_seq 增量取事件，发现缺序重新取全量 |
| GET R/sources/{alias} | 重新核权与登记访问后返回对应原文版本、位置或获准的官方引文定位。证据转现有 retrieval/source/{id} 并再核权 |
| POST R/consents | step_id、manifest_digest、route_version、amount_cap、choice=approve/deny/revoke。200 返回核准回执，拒绝或撤销不再外发 |
| POST R/control | action=pause/resume/cancel、reason。202 返回受理状态，恢复前核对当前版本、费用和断点，不能解除待核 |
| POST R/parts/{part_id}/revisions | prior_revision、text、source_aliases、reason。仅我方陈述或回应，201 追加人工修订，不改对方实际意见或中立意见 |
| POST R/issues/{issue_id}/actions | action_key、kind、target_id、target_revision、reason。补证附 owner_id、title、matrix_version；其余返回本案定位与待复核编号。201 不等于任务完成 |
| POST R/issues/{issue_id}/dispositions | choice=accept/reject/defer/return/resolve/reserve/reopen、reason、scope、依据版本及可选 action_id。200 追加律师处置，重大冲突还须核实账本的律师决定 |
| POST R/decisions | review_set、content_digest、choice=approve/reserve/return、scope、reason、residual_risks、strategy_effect。200 记录主办对指定底稿的决定，reserve 须带未解问题、不确定性和条件。仅限正式运行 |
| GET R/compare?other={id} | 同一争点、同类用途、两个获准版本，返回逐项增删、依据、回应和风险变化；禁止把演练与正式稿合成 |
| POST R/hearing/turns | 仅互动场。seq、kind=statement/exhibit/answer/clarify/defer/out_of_scope/amend/objection、text、source_aliases，答复必带 question_id，修订带 previous_id，举证带 purpose。201 记录并提示下一步，不直接外发 |
| POST R/hearing/end | review_requested 布尔值、reason。202 返回复盘或结束状态。GET R 在互动场返回独立问答、未练清单和复盘。再练经新计划建立新会话 |

通用字段约束采用 UUID、带时区 ISO 8601、人民币六位小数字符串；立场和模式枚举白名单。行数 1～20，同一请求下每类引用最多 100，重复或越界拒绝。争点与相对方各 1～300 字，正文最多 4000 字，理由和范围各 1～1000 字。source_aliases 只指当前快照；无引文时必须列明缺失原因。首版转办类别 supplement、verify_fact、verify_law、revise。

### 预检与受理示例

以下编号和摘要为合成示例。代理立场由主办核对现有登记，示例中的 claimant 代表请求方，respondent 代表相对方；多方必须显式选择演练对象。服务端按材料清单和有效授权取交集。外发由单独接口授权。

```json
{
  "mode": "standard",
  "side": "claimant",
  "opponent": "合成相对方乙",
  "issue": "借款是否足额交付",
  "rows": [{"id":"00000000-0000-4000-8000-000000000001","revision":2}],
  "cutoff": "2026-12-23T09:30:00+08:00",
  "as_of": "2026-12-01",
  "route_id": "local-verified",
  "max_rounds": 1,
  "amount_cap": "0.000000",
  "excluded": [],
  "actual_statements": []
}
```

受理输入示例为 `{"plan_id":"00000000-0000-4000-8000-000000000002","digest":"示例摘要","confirmed":true}`。有效模式为 standard、limited、practice。可选 parent_run_id 创建复核版或再练，source_issue_id 仅用于另开练习。可选 source_ids 限定追加的获准片段，actual_statements 每项含 unit_id、speaker、位置和主办确认，excluded 每项含行号及理由。必须说明未覆盖范围，不能排除重大必查项后直接批准。

```json
{"request_id":"00000000-0000-4000-8000-000000000003","data":{"id":"00000000-0000-4000-8000-000000000004","revision":1,"state":"QUEUED","seq":1}}
```

### 角色输出

所有结果须含 step_id、snapshot_digest、skill_version、covered、uncovered 及结构化 records。身份、时间、执行路径、调用号和核验状态由服务端填充。每条 ref 指向 alias、版本、原文区间和引用用途；引用断言必须可定位，缺项只能标未知。下列为核心记录节选，界面代号不替代数据库主键。

```json
[
  {"kind":"claim","key":"P01","element":"实际交付","text":"两件材料分别记载64万和57万","refs":["E01","E02"],"condition":"交易对应待核"},
  {"kind":"challenge","key":"A01","target":"P01","origin":"simulated","text":"怎样解释7万元差额？","refs":["E01","E02"],"risk":"major","impact":"全额交付依据"},
  {"kind":"response","key":"R01","target":"A01","choice":"gap","text":"差额待核，不推断支付与否","refs":["E01","E02"]},
  {"kind":"check","dimension":"sufficiency","status":"insufficient","parts":["P01","A01","R01"],"refs":["E01","E02"],"reason":"现有记录不能解释差额","route":"supplement","repair":"核对分笔付款和收款确认"}
]
```

C18 起稿另含诉请、规则版本、证明责任、替代解释；回应 choice 为 support/narrow/gap/unable。C19 模拟意见只能为 simulated，真实意见从人工核验记录按 actual 单列。C20 的七项键为 completeness、accuracy、sufficiency、adverse、law、burden、consistency，状态为 pass/issue/insufficient/not_run。七键唯一齐全，遗漏由程序标 not_run，模型不得填补执行状态。模型不能给出审批动作。

### 重试和转办事务

先重验当前权限及结果可见性，再根据身份、任期、案件、动作、目标、唯一键检索已提交回执。同内容仅回原标识；冲突 409。新写按固定顺序锁案件、运行、要件及预算，核对修订和来源。补证复用 V0.7 任务业务逻辑，同事务创建 case_task（related_id 仍为要件）、要件派单版、action 和审计，避免两个 HTTP 写入部分成功。相同 action_key 不重复派发。外部任务状态回查只更新转办进度。

统一错误为 `{"request_id":"示例","error":{"code":"STALE_REVISION","message":"依据已变化，请重新核对","retryable":false}}`。400 格式错误，401 未登录，403 动作越权，404 范围外，409 状态、额度、幂等或审查阻断，412 版本/计划过期，422 引用组合或角色输出非法，503 依赖未就绪。拟新增 REVIEW_BLOCKED、BUDGET_BLOCKED、MODEL_UNAVAILABLE 等业务码及可见修复入口。错误不泄露外案数量、原文、凭据或其他案件额度。
