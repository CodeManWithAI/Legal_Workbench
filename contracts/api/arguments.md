# 案内法律论证 API · V0.8

业务根路径为 `/api/v1/cases/{case_id}/organization/arguments`。使用现有同源会话、CSRF 和 no-store 信封。所有 POST 必须携带 UUID 格式的 Idempotency-Key。已有运行的写请求另传 If-Match，值为双引号包裹的运行修订号。响应为 request_id 与 data，错误为 request_id 与 error。仅办理中案件的当前主办，在本人任期内有权操作。案件成员变动先重新核权，历史授权不随 URL 或重试继承。

日常库须安装 `v19_argument_review` 并设置 `CASEAXIS_ARGUMENTS=1`，在任主办才有案内入口。默认只提供我方稿。另启 `CASEAXIS_ARGUMENT_STANDARD=1` 后才有五步自动检查，仍要求主办预检、确认及可用本机登记。没有符合条件的生成模型时，允许手工准备和保存。云端和付费配置不在本期接口接受范围内。

| 方法与路径 | 结果 |
|---|---|
| GET /options | 200，继承要件矩阵行、事实、来源、法源和版本，另有 standard、route_id、blockers、最近 20 份人工稿及 20 次运行 |
| POST /plans | 201，固定材料、范围、版本和授权，返回 plan_id、snapshot_id、digest、expires_at、quote、steps、sources、differences、uncovered、blockers、can_draft、can_start。15 分钟内有效，不执行推理 |
| POST /drafts | 201，使用 plan_id、digest、text 追加独立人工稿。每个计划一稿，修改另做预检。返回 id |
| POST /runs | 202，确认预检摘要，写入运行、预算、步骤、待派发事件和审计，返回 id、revision、state、seq。相同计划不可重复受理 |
| GET /runs | 200，按 issue_key、mode、state 过滤，limit 1～100，默认 20，cursor 使用上次返回的 next_cursor。结果含 items、total、next_cursor |
| GET /runs/{id} | 200，运行版本、状态、允许动作、来源、真实主张、按版本排列的意见、独立检查、未覆盖项及费用。after_seq 只裁剪事件，正文总按当前权限重新读取 |
| GET /runs/{id}/sources/{alias} | 200，校验当前运行的同版来源，返回 alias、kind、id、version、text。证据用 id 继续访问原有 retrieval/source 接口 |
| POST /runs/{id}/control | 202，action 为 pause、resume 或 cancel，reason 为 1～1000 字。暂停不重置时限，已发请求不会再次发送 |

## 预检

预检和运行详情都返回只读的 `differences`。例如同一要件的借条记载 64 万元，回单记载 57 万元。

```json
{"differences":[{"element":"M01","refs":["E01","E02"],"difference_yuan":"70000.00","status":"pending_verification"}]}
```

服务端从本次冻结的要件和两份原文计算绝对差额，金额为保留两位小数的人民币元字符串。状态只表示材料记载有差异，不能推定借款已交付或未交付。点击两个编号分别核对原件。无法确定唯一证据对或运行已失效时不展示对应金额。缺少差额提示不表示金额一致。该提示不会改变审批结果或写入事实账本。

下列编号是示意值。首次提交须用 /options 的有效行及最新 revision。一次选择同一请求、同一争点的 1～20 个不同确认要件。多行需要 group_reason，排除项为 id 和 reason。主办不选的同名行不会自动纳入。side 的 claimant 为请求方，respondent 为被请求方。opponent 与 issue 各限 300 字。cutoff 是带时区的材料截止时间，as_of 是适用日期。支持 manual 和 local-verified 两种 route_id，受理时与当前配置摘要逐项比较。

```json
{
  "mode":"standard","side":"respondent","opponent":"合成请求方甲","issue":"借款是否足额交付",
  "rows":[{"id":"00000000-0000-4000-8000-000000000001","revision":2}],
  "cutoff":"2026-12-23T10:00:00+08:00","as_of":"2021-06-01",
  "route_id":"local-verified","max_rounds":1,"amount_cap":"0.000000",
  "actual_statements":[],"excluded":[]
}
```

来源编号 M 为矩阵内容版，F 为有效已核事实，E 为纳入的原文版本，L 为律师核对的法源定位。只有与对方身份相符并由主办逐条确认的整段原文才可写入 actual_statements。每项包含 unit_id、speaker、quote、confirmed，依次为选中 E 原件片段的 id、opponent、整段原文和 true。预检没有此类内容时返回空列表，不生成实际答辩。角色输入不携带账户、文件路径和数据库主键。

## 保存与受理

分别将下列两份请求中的编号和摘要换成预检回执。人工稿为 1～4000 字，不会作为机器输出或自动发送给模型。

```json
{"plan_id":"00000000-0000-4000-8000-000000000002","digest":"预检返回的摘要","text":"核对收款凭证后再确定主张范围。"}
```

```json
{"plan_id":"00000000-0000-4000-8000-000000000002","digest":"预检返回的摘要","confirmed":true}
```

```json
{"request_id":"00000000-0000-4000-8000-000000000003","data":{"id":"00000000-0000-4000-8000-000000000004","revision":1,"state":"QUEUED","seq":1}}
```

## 执行与失败

如需关联复查，预检可传 parent_run_id。只接受同案、同一主办任期、同一模式、同一组要件下的已终止或依据失效的可复查版本。仍在执行或待核账的版本不能以复查绕过。旧版仅作关联，不复用旧授权、决定或自动把历史引文带入新稿。确认受理时，一并记录新旧运行及快照关联，旧版依据失效的待审运行移入历史。

反方只在本次快照的 E 编号内按反向材料、已核实际陈述、异议及更正词查找线索，随后核对其余片段。优先顺序不改变材料总数、原文、说话人或证明方向。处置、修订和决定见[主办复核接口](argument-decisions.md)。

- 对应[结构化角色及本机生成契约](argument-roles.md)。C18 起稿、C20 独立预读、C19 质疑、C18 逐项回应、C20 对照。前两项输入互不依赖。没有质疑时跳过回应，跳过不计成功。按步骤写入独立绑定与预占。单独起稿模式仅执行第一项，不能批准。
- 标准模式本机任务最长 15 分钟。专用队列只传编号。发出前中断则租约到期后恢复，已发但受理不明则进入 PENDING_COST。相同调用号只核账一次，取消、失权或旧代次不接收正文。只有未使用的额度可以释放。各级上限均按本期零元政策执行。查看费用使用任务级账本，不能将三层预占求和。
- 400 字段错误，401 会话失效，403 无主办权限，404 对象不在可见范围，409 状态、受理或 idempotency 冲突，412 计划、材料或修订过期，422 引用组合非法，503 服务未就绪。审核失败不会自动调用其他模型。预检重试重新校验权限和版本，审计仅保留标识、摘要、结果状态。
- 接口与隔离测试见 [预检](../../tests/test_arguments.py)、[调度](../../tests/test_argument_worker.py)、[原件联测](../../tests/test_argument_amounts.py) 和 [路由清单](organization.json)。

## 扩展模式

两项扩展均使用 v19 已有结构，依赖日常论证和标准检查。无需升级日常数据库。开关默认关闭，前后端不接受云端或正价路线。部署时须先完成本机模型登记和相应授权。

### 有限交锋

设置 `CASEAXIS_ARGUMENT_LIMITED=1` 后，options 返回 limited。预检可传 `mode=limited` 和 `max_rounds=2`，其他上限拒绝。标准模式保持一轮。扩展预留 20 分钟、7 步，首轮 C19.survey.1 的 directions 必须逐项报告事实、证据、法律关系、举证责任、法律适用、程序、请求与计算。可选值为已检查、不适用、缺少材料、范围受限、尚未检查。后三类阻止批准。C19.followup.1 只接收有新疑点的目标及理由类别，拒绝用重复问题增加轮次。C18.rebuttal.1 只回应新增质疑。C20 读取本次两轮有效意见和独立预读。未执行的可选步骤显示 SKIPPED。时间不足时保留独审时间并记录未查原因。

同一任期、争点和模式下传 parent_run_id 复查，预检返回 changes。确认后保存关联版本，详情 comparison 按要件给出新旧意见和风险。依据以来源种类和稳定编号对齐，旧依据不再可见时不返回旧稿。复查沿用原幂等、同案范围和审批约束。

### 模拟开庭

设置 `CASEAXIS_HEARING=1`，在 `CASEAXIS_HEARING_GRANTS` 中以空格列出获准的 `案件UUID/本任期主办case_member的UUID`。使用单独的 `.local/practice-local.json` 登记，结构同本机论证，verification 固定为 PRACTICE_ZH_JSON_V1。每次请求及派发前后重验。没有许可时详情不返回 practice，写入返回 404。历史记录按获准范围读取，正式论证及其他用途不能消费演练回执。

`POST /runs/{id}/practice` 以正式运行号为入口，携带正式运行的 If-Match 和独立幂等键。返回 201，仅含演练运行号、修订号、状态、事件序号。详情 practice.items 列出该争点当前主办的场次和问答。正文只保存在演练表。

| action | 请求与行为 |
|---|---|
| start | confirmed 为 true，绑定详情中的 binding，limit 为 1 或 2，提交 statement、purpose、element 和 refs。新建 PRACTICE 运行，先独立预读，再单问。限时 30 分钟，最多 3 或 4 次零费本机生成 |
| answer、revise、clarify、defer、outside | 以下动作均传 session 和该场 revision。提交 text，回应及修订还需附 refs，限定在已授权材料内 |
| pause、resume、end | 等待律师时可暂停，重验后可恢复，结束不触发复盘 |
| followup、review | 逐次传 confirmed 为 true。第一次澄清或暂缓后可确认追问。未答时请求复盘会保留未答记录 |
| object | 复盘后提交异议 text，追加记录，保留原复盘 |
