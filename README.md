# 案轴 CaseAxis · 法律诉讼工作台

## 在这台电脑上使用

1. 双击工程根目录的 **启动案轴.bat**，等浏览器自动打开。启动窗口会自行关闭。
2. 输入账号 `lead` 和你设置的密码，点击「登录」即可进入「工作首页」，下方「我的案件」保留查询和建案入口。如果浏览器没有弹出，请打开 [本机登录页](https://127.0.0.1:17443/login)。
3. 用完后先在右上角「退出登录」，再双击 **停止案轴.bat**，这会停止案轴前后端及三个数据容器，保留案件、密码和数据卷。关闭浏览器不会自动停止服务。

重复双击启动会复用正在运行的工作台。Docker Desktop 未运行时启动脚本会尝试拉起它，冷启动请稍候。首次初始化空演示库时，启动窗口会要求输入两遍主办账号的密码（12 至 512 位），输入时字符不回显。已有密码不会被覆盖。请为本机 PoC 单独设置密码，不要用于其他系统。

## 案由目录和律所规则包

在新建、编辑案件时按类型选择常用案由。日常 v21 中由在任主办确认适用版本，律所管理员在「管理 → 规则包管理」单独维护发布。旧库保留登记能力，不自动升级。参见[使用说明](apps/web/案由与规则包操作指南.md)、[接口](contracts/api/cause-rule-packs.md)、[升级](database/UPGRADE.md#v21_cause_packs)和[验证记录](tests/reports/cause-rule-packs.md)。

## V0.9 案内诉讼策略比较

主办可从已批准或保留争议的正式论证进入「比较诉讼策略」，确认委托目标，编辑主方案和备选路径，逐项对照依据、风险、行动条件、时间和成本，再保存版本并记录选定、退回或暂缓决定。新收件只标记关联路径需要复核，不自动派单、审批、生成文书或调用模型。参见[策略比较操作指南](apps/web/策略比较操作指南.md)、[接口契约](contracts/api/strategy.md)及[验收记录](tests/reports/strategy-comparison.md)。

## V0.8 案内法律论证 · 开发验证版

在[日常库升级](database/UPGRADE.md#v19_argument_review)后设置 `CASEAXIS_ARGUMENTS=1`，主办可在「法律研究 → 要件矩阵」选择已确认的要件，进入「法律论证」。核对代理立场、争点及依据，预检后可手写并保存草稿。未登记可用本机生成模型时会显示未就绪。启动旧版本数据库不会自动迁移。

另设 `CASEAXIS_ARGUMENT_STANDARD=1` 启用标准检查。使用已核准的本机零费用模型时，可查看我方起稿、实际原话、反方模拟质疑、逐项回应和七项审查。主办可选择补证、核实事实、复核法律依据或修订论证，再决定底稿的适用范围。实际生成质量待独立联验。有限交锋和互动开庭已接入独立开关，默认关闭。参见[扩展操作指南](apps/web/法律论证操作指南.md#有限交锋与补证复查)和[授权说明](contracts/api/arguments.md#扩展模式)。

[法律论证操作指南](apps/web/法律论证操作指南.md) · [业务接口](contracts/api/arguments.md) · [模型登记](contracts/api/argument-roles.md) · [工程验证记录](tests/reports/argument-review.md)

第 5 版标准角色提示沿用第 2 版 JSON 输出格式。独立预读要求每对已查原件只列一次待核差额，引用两份金额原句。单证和规则意见分列，后续步骤不必重复金额。漏引、遗漏、混用或重复会停止生成，程序不会补引。更新前的自动生成预检需重新办理。参见[独立预读差额核对](tests/reports/argument-review.md#独立预读差额核对)和[分角色离线验收](tests/reports/argument-review.md#分角色离线验收)。离线检查不访问真实案件或付费服务。

使用[固定虚构样本的拒收回放](tests/reports/argument-review.md#固定虚构样本的拒收回放)查看触发句、原文依据及修复前后的校验结果。仅用于合成联验，日常案件不保存回放副本。

2026-12-23 [第八批真实联验](tests/reports/argument-review.md#第八批真实联验)已停止。第 5 版独立预读只列一条 7 万元待核差额，同时引用借条与回单，未再出现[第七批漏引](tests/reports/argument-review.md#第七批真实联验)。补证说明触发履行事实校验，整步拒收，后四步未执行。真实五步和律师盲评仍待验收。[第 06 版离线复验](tests/reports/argument-review.md#第-06-版离线修订)已完成。工程上级目录的 `产出/案轴V0.8-验收准备包-06` 提供本批摘要、离线对照和试标入口。

## V0.7 法律分析工作台

2026-12-23，用户体验后确认[证据挖掘至派发补证任务的七步流程](tests/reports/case-reasoning.md#用户验收)通过产品验收。

按[升级指南](database/UPGRADE.md#v18_reasoning)启用后，主办在办理中的案件打开「法律研究 → 要件矩阵」，选择案型建议或新增要件。每行对应一项诉请下的争点和要件。分别关联已确认事实、支持和反向材料、已核验的法律引用，核对举证责任、缺口及补证建议。律师可修订、确认或驳回，向本案成员派发补证。原件或法源发生变化后，先核对标为「需复核」的行。

本地核查建议包括民间借贷的交付、合意和清偿方向，其他案型提供通用问题。确认只记录主办对这一版分析的意见。登记法源使用「法律研究 → 法律检索」中的公开引用。不会自动调用计分工具或给出裁判结论。

[法律分析操作指南](apps/web/法律分析操作指南.md) · [矩阵接口](contracts/api/case-reasoning.md) · [跨阶段验证](tests/reports/case-reasoning.md)

## V0.6 收尾 · 从发现到事实账本

日常库升级至 `v17_fact_link` 后，主办可在已采纳的发现下选择「转为事实候选」。所有引用须已有本案有效的已确认目录条目。填入候选表述、时间和各条用途后送核。律师在账本核对原文与用途并确认后，可在时间轴、证据图谱与要件矩阵回查。采纳、送核、律师确认分别记录。

## V0.6-5 本案证据挖掘

按[升级指南](database/UPGRADE.md#v16_mining)启用后，在任主办在「证据管理 → 证据挖掘」核对已纳入的原文、待证事项和分析方式，确认后启动六路初查。可决定批准或跳过一批专项，逐项回到原件复核。采纳只记意见。

本版使用本地规则和可选的本机 BGE-M3 语义关联，分析本案实际输入，未使用生成式模型。无付费和材料外发。金额核对以借贷场景为主，金额差异、同名、语义相近均需人工核对。每次最多 100 段，每路最多展示 12 条发现。详见[操作指南](apps/web/证据挖掘操作指南.md)、[运行契约](contracts/api/evidence-mining.md)、[工程验收](tests/reports/evidence-mining.md)。

## V0.6-4 证据图谱

在获授权案件的「证据管理 → 证据图谱」中沿人物、金额、事件和证据查看直接关系及原文版本。虚线表示待核。详见[图谱操作指南](apps/web/证据图谱操作指南.md)和[工程验收](tests/reports/evidence-graph.md)。

在主工程目录执行 `.\apps\business-api\.venv\Scripts\python.exe -m scripts.graph_stack start` 启动专用 Neo4j，再启动日常工作台。首次配置后需重启工作台以加载本机配置。将命令末尾换为 `status` 可检查连接，换为 `stop` 停止图服务并保留卷。只映射本机 27479 端口，独立于其他 Neo4j 实例。服务未启动仍可查看直接关系，无法查两跳路径。v14 无需迁移。

## V0.6-3 工作台内的智能体演练

2026-12-23，独立演练通过产品验收。主办在日常工作台进入案件后，可从「智能体演练 → 智能体运行」切入演练。首次集成后如旧工作台仍在运行，请在保存操作后重启工作台。启动 Docker Desktop 后，双击本目录的 **启动智能体演练.bat**。在当前页面用演练主办的独立密码进入，选择「退出演练」后可继续办理原案。

本机需保留已配置的同级 AxisLab 工作树。入口使用本机开发服务器的专用转发，演练库固定在 v15，日常库走 v14 → v16 → v17 → v18。当前案件和日常身份不会传给演练。演练判断来自固定样本。六路挖掘使用日常工作台已纳入的本案材料。日常启动不自动启动演练。详见[演练环境说明](apps/ai-service/演练环境.md)、[操作指南](apps/web/智能体运行操作指南.md)及[验收报告](tests/reports/agent-orchestration.md)。

## 桌面工作台改版

按 PRD V3.11 §15.12 先行调整现有办案界面。启动后登录，或在已运行的工作台中刷新。点击左侧「工作首页」回到个人视图，顶栏按钮可收起或展开导航。

案内导航按「案件资料」「证据管理」「事实梳理」「协作与管理」分组。桌面点击组名展开，在组内点「固定此组」可同时保留多个常用分组。固定偏好按成员保存在当前浏览器中。进入阅卷时自动收起导航，可用顶栏按钮展开。窄屏在顶部横向切换分组。

- 案件概览展示下一步、待办和四项核心统计。点「全部统计」或「案件基本信息与团队」查看明细。最近操作显示两条，全部记录可从「协作与管理」查询。
- 「证据管理 → 原始材料」按文件名、提供人和收件状态列出原件。点文件名打开详情，关闭后可换件。收件和来源核对仍在证据收件办理。
- 「证据管理 → 证据目录」按行查看证明目的、原文数量与核验状态。点行展开详情，或点「展开全部原文」连续核对。刚完成确认时直接展开，便于回查。
- 「事实梳理 → 事实账本」选中命题后查看右侧详情。点「定位原文」核对依据，再返回账本继续编辑。补证任务可从「协作与管理 → 补证与核查任务」进入。

1. **从首页找案。** 可见案件总数取自服务端。主办、参与和办案任务按当前页统计，多页时标明本页。点主办或参与筛选本页，点案名进入概览，点「返回我的案件」回到查询位置。办案任务对应现有的补证与核查任务，点任务可打开该案收件页。
2. **查看办理进度。** 案内左侧导航按工作分组。概览中的原始材料可直接进入明细，来源待核和来源已核可在「全部统计」中进入明细。来源确认、人工纳入、律师确认分别统计。
3. **对照原件。** 打开「证据管理 → 解析与复核」，左侧选件，中间回查原件，右侧核验。可拖动分隔条或聚焦后按左右键调整宽度。「下一件」只浏览。「核验并下一件」确认本件所选范围，成功后继续。留疑清单仅保留在本次审阅会话，正式确认仍在拆分与归并中办理。
4. **查看时间轴。** 从「案件时间轴」进入，使用账本内的「表格／时间轴」切换，共用筛选。时间可选事件发生时间或材料记录时间，日期不明的命题单列。事件类型采用已有候选主题。

操作细节见[连续核验与回执处理](apps/web/材料解析操作指南.md#连续核验)和[时间轴使用说明](case-facts-guide.md#对照两种时间)。本次不运行混合检索、智能体挖掘或案件问答。未开放的分析、日程与文书能力不提供模拟入口。见[桌面工作台验证记录](tests/reports/desktop-workbench.md)。

## V0.6-2 北大法宝法律检索（计分检索受限）

v14 在「法律研究 → 法律检索」提供本地发送预览、公开引用与版本核验。在任主办可分别手动核对个人法宝账户总积分和关键词工具单价。案卷与证据包留在本机。只有总余额和价格快照时，计分工具仍关闭。默认启动不会迁移日常库或调用法宝。

参见[律师操作指南](apps/web/法律检索操作指南.md)、[升级演练](database/UPGRADE.md#v14_legal)、[接口与对账](contracts/api/legal.md)、[平台能力核对](contracts/api/pkulaw-capabilities.md)及[验收记录](tests/reports/legal-research.md)。

## V0.6-1 本案检索

新增「证据管理 → 本案检索」与「解析与复核 → 待核线索」。启用 v13 后，新材料获准解析完成自动入队，历史材料由主办按案补建。默认库不变。见[使用指南](apps/web/本案检索操作指南.md)、[隔离部署](database/UPGRADE.md#v13_retrieval)及[验证记录](tests/reports/hybrid-retrieval.md)。

## OpenSpec 变更进度与规划

下表按交付顺序列出能力。实际启用取决于库版本、案件权限及本机服务，工程验证与律师验收分别记录。

| 顺序 | 变更 | 首个可验证的结果 |
| --- | --- | --- |
| V0.6 第一步 | [hybrid-retrieval](openspec/changes/hybrid-retrieval/proposal.md) | 新材料完成获准解析后自动建本地索引，历史材料由主办按案补建。在审核区查待核线索，核验纳入后在本案检索中用关键词、语义和结构化条件查款，回查正反依据。 |
| V0.6 第二步 | [legal-research](openspec/changes/legal-research/proposal.md) | 公开引用核验、适用版本回查和发送预览。计分查询仍关闭。 |
| V0.6 第三步 | `agent-orchestration` | 以固定证据包演练并行任务，检查预算、超时恢复、运行状态和审计记录。 |
| V0.6 第四步 | `evidence-graph` | 用 Neo4j 追查人物、资金、事件和证据关系，逐条回查原文。推测关系仅供审核，不进入正式依据。 |
| V0.6 第五步 | `evidence-mining` | 本案六路本地初查，按需追加最多一次专项核查，逐条展示依据、未覆盖范围和待复核发现。 |
| V0.6 收尾和 V0.7 | [case-reasoning](openspec/changes/case-reasoning/proposal.md) | 挖掘线索送核、要件矩阵、律师判断与补证任务。 |
| 后续案件分析 | `litigation-strategy` | 对抗论证、策略与报告。 |
| 补证与交付 | `supplementary-analysis`、`task-and-cost-management`、`poc-acceptance` | 补交材料后核对影响范围，核对任务和成本，完成 PoC 验收。 |

2026-12-22 范围调整：取消 V0.8 案件智能问答，后续开发和 PoC 验收均不依赖该能力。本案检索、法律检索、原文回查和补证增量分析保留。

混合检索首轮还要验证跨窗口更正后的受影响索引重建、撤权后旧结果失效，以及无命中、无权访问和单路失败的不同提示。记录召回质量、索引延迟与未覆盖范围。界面评审沿用现有三栏阅卷和时间轴，继续核对草稿回跳、录音回听和冲突双方原文对照。

## V0.5 本轮验收

2026-12-21，用户试用后确认通过证据整理流程和案件回收站的产品验收。证据整理 45/45 项、回收站 3/3 项已登记。律师节时比例尚无同条件计时数据。详见[证据整理验收](tests/reports/evidence-workflow-acceptance.md)和[回收站验收](tests/reports/case-recycle-bin.md)。

| 提交 | 交付内容 |
| --- | --- |
| `0d53db7` | 本地语义检索、Flash 网关、固定合成样本及评测 |
| `bc2806d` | 材料核验、全案目录、事实账本、冲突核查、语义授权与计量 |
| `ea0b0f3` | 主办移入及恢复案件、访问隔离与操作历史 |

## 案件回收站

在任主办打开案件详情，点击「更多 → 删除案件」并确认移入回收站。可从「我的案件 → 回收站」恢复。原件、内部案号和历史记录保留。详见[案件管理操作说明](case-management-guide.md)。前后端需同时使用支持回收站的版本，旧服务不识别移入状态。

## V0.5 AI 一键生成事实账本

主办进入「事实梳理 → 事实账本」，点击「AI 一键生成事实账本」为尚未关联命题的有效原文生成候选。可手动新增、回查原文、修改、确认、标记争议或驳回。候选不会自动生效。详见[操作说明](case-facts-guide.md)。

## V0.5 主办律师直接确认

「拆分与归并」中，主办可选「保存草稿」或「确认生成证据条目」。后者自动保留提交版本和确认决定，说明选填。未纳入的引用需先核验。助理选择「提交律师复核」，由有权律师处理待确认稿。

## V0.5 全案目录草稿

在「证据管理 → 拆分与归并」选择全案、选件或当前单件，点「AI 一键整理草稿」，先审建议再逐件核验。保留「新建草稿」。详见[操作说明](apps/web/证据整理操作指南.md)及[接口](contracts/api/evidence-workflow.md)。使用 v11 解析结果与本地 BGE-M3 主题和相似度比较，拆并、原文节选与拟证明事项使用规则。没有调用云端生成模型。仅本次页面保存预览，正式保存和确认分别进行。旧服务须切换至包含 /parsing/plan 的新版后端才能使用。

## V0.5 证据整理流程

[本地工作台操作指南](apps/web/证据整理操作指南.md) · [开发自测与待验项](tests/reports/evidence-workflow-self-test.md) · [单件批量接口](contracts/api/evidence-workflow.md) · [事实与核查建议](contracts/api/workflow-hints.md) · [合成语义评测](tests/reports/workflow-semantic.md)

左侧「成本与用量」可选案查询。从案件内进入直达本案，主办可查可见材料的本地解析调用次数、耗时和外部费用。隔离测试任务费用单列。统计不含未写入调用账本的本地语义辅助。启用 v12 后，语义辅助费用在复核页单独显示。

「事实梳理 → 冲突核查」选择已有至少两处不同依据的命题，点击「AI 一键冲突核查」。BGE-M3 在本机匹配相似原话，规则提示否定、条件、承诺、转述与履行表述差异。单次最多 100 处，每处前 1000 字。无匹配不代表没有冲突。可回看、忽略、带入表单修改登记或手工新增，处理决定仍由律师作出。

桌面 Web 默认使用 v11 本地解析。进入「证据管理 → 原始材料」，展开「办理指引与进度」，选择文件继续。已有结果可直接核对，普通片段可集中核验并纳入，疑点逐项处理。草稿由律师另行确认生成条目。后续可进入事实账本、来源分组或冲突核查。

可选的 v12 语义辅助默认关闭。仅在混合部署、主办按案授权、材料分级及各层预算均满足条件时，新材料才可触发 Flash 分析。历史材料不会补跑。详见[隔离升级演练](database/UPGRADE.md)、[百件性能实测](tests/reports/evidence-directory.md)和[工程报告与试用步骤](tests/reports/evidence-workflow-acceptance.md)。

## V0.5 材料解析

[工程验收报告](tests/reports/document-parsing-acceptance.md) · [律师操作指南](apps/web/材料解析操作指南.md) · [解析接口及复核示例](contracts/api/parsing.md) · [升级与回退](database/UPGRADE.md)

本地 PoC 需要 v11_parsing、[文档解析环境](apps/document-parser/README.md)和[媒体解析环境](apps/media-parser/README.md)。桌面库默认关闭新入口。使用隔离验证库时，确认具备依赖和迁移后通过 CASEAXIS_PARSING=1 启用并重启应用。历史收件只在主办选择后排队。外部模型费用为零，自动结果须经人工核对和纳入。

## V0.5 AI 基础设施

本机合成样本验收已通过。[查看验收范围、实测结果及限制](tests/reports/ai-infrastructure-acceptance.md)。

本版提供独立调度、模型网关、五类队列、本地 BGE-M3、授权进度与计量。律师仍用原工作台。可选服务安装后跟随桌面启停，停用时保留原办案功能。验收只处理固定合成样本，常规启动、检查和回归均不向云端提交请求。详见 [安装和故障排查](V0.5.md)、[云端合成实测](tests/reports/ai-cloud.md) 和 [升级与回退](database/UPGRADE.md)。

## V0.4 证据整理 · 已归档

2026-12-19 四项验收意见已按确认方案处理。冲突历史保留原决定，每次回看原文均登记对应引用。采用 PostgreSQL 参数化检索，保留独立的冲突版本表。修订后全量回归 107 项通过。详见 [OpenSpec 验收报告](tests/reports/evidence-organization-acceptance.md)。代码已提交 `d892984`。[归档记录](openspec/changes/archive/2026-12-19-evidence-organization/proposal.md)包含本轮验收修订。

打开本人案件，点击 **证据管理 → 原始材料**。已有收件可以从回执的「定位到材料库」进入。查看原件、搜索人工标注、核验片段后，可以将一份 PDF 拆成多件证据，或将连续截图归并为一件。事实账本可从旧版引用回到原文，材料来源、信息来源和八类冲突由人工分别核验。

初次验收先看[升级与恢复](database/UPGRADE.md)。运行中的 V0.3 后端不会显示新入口，需在备份核验后用新版服务启动。沿用现有七个账号，助理需分别取得原件查看和草稿编辑权限。仅限虚构或脱敏材料，不调用 AI、OCR 或语音转写。在工程根目录运行以下命令可生成十件练习材料。

~~~powershell
.\apps\business-api\.venv\Scripts\python.exe -m tests.organization_samples
~~~

[验收操作](V0.4.md) · [测试报告](tests/reports/evidence-organization.md) · [接口](contracts/api/organization.md) · [开发任务](openspec/changes/archive/2026-12-19-evidence-organization/tasks.md) · [归档规范](openspec/changes/archive/2026-12-19-evidence-organization/specs/) · [正式规范](openspec/specs/)

## V0.3 证据收件 · 已归档

从案件详情的「证据收件」进入，支持补证任务、分片续传、逐件回执、离线检查、原件核验、来源核对及纠错。沿用七个账号和密码登录，上传、原件查看、整理分别授权。仅使用合成材料，不接入 AI。生成样本用 `.\scripts\axis.ps1 samples`，单独检查收件环境用 `.\scripts\axis.ps1 intake`。

[操作说明](V0.3.md) · [测试报告](tests/reports/evidence-intake.md) · [接口](contracts/api/intake.md) · [开发任务](openspec/changes/archive/2026-12-18-evidence-intake/tasks.md)

## V0.2 案件管理 · 已归档

用 `lead` 登录，在「我的案件」点「新建案件」，为自己创建一件模拟案件。打开「团队与权限」添加协办和助理，给助理授权、撤权后再授权。把这件新案交给 `successor`，换号后逐项确认授权并查看「操作记录」。请保留初始案件用于对照。详细步骤见[操作说明](case-management-guide.md)。

V0.2 支持建案、编辑、团队管理、授权、主办交接和操作追溯。V0.2 的上传权用于记录授权，V0.3 已接通实际收件。首次升级先看[数据库升级与恢复](database/UPGRADE.md)。[任务清单](openspec/changes/archive/2026-12-18-case-management/tasks.md) · [接口](contracts/api/case-management.md) · [测试报告](tests/reports/case-management.md)

## 已归档功能与正式规范

本机 PoC 使用账号密码直接登录。按用户确认的[简化登录方案](openspec/changes/archive/2026-12-18-simplify-local-login/proposal.md)，[原设计](openspec/changes/archive/2026-12-18-project-foundation/design.md)和 [PRD V3.8](../开发参考文档/案轴CaseAxis_产品需求文档PRD_V3.8_PoC验证版.md) 中的手机验证步骤已取消。历史报告保留当时的测试结果。

| 正式规范 | 已交付功能 |
| --- | --- |
| [本机运行](openspec/specs/local-runtime/spec.md) | 本机 HTTPS、PostgreSQL、Redis、MinIO、依赖检查及重启保留数据 |
| [桌面登录](openspec/specs/desktop-login/spec.md) | Windows 双击启停、密码登录、七个独立测试身份 |
| [认证与会话](openspec/specs/user-auth/spec.md) | 登录失败限制、会话时限、设备数量、退出与撤销、身份审计、敏感操作密码复核 |
| [案件工作台](openspec/specs/case-workbench/spec.md) | 按有效成员关系查询案件、搜索、筛选、分页、建案、案件详情五个页签和主办资料维护 |
| [案件团队](openspec/specs/case-team/spec.md) | 增减成员、按范围分别管理上传、原件查看和整理权限、交接与逐项确认 |
| [操作审计](openspec/specs/case-audit/spec.md) | 主办查看本案历史，其他成员仅查看本人操作 |
| [证据收件](openspec/specs/evidence-intake/spec.md) | 补证任务、来源登记、分片续传、独立交付与回执 |
| [原件管理](openspec/specs/evidence-originals/spec.md) | 离线检查、只读版本、来源核对、补正和误传封锁 |

[案件管理归档](openspec/changes/archive/2026-12-18-case-management/proposal.md) · [V0.2 验收与归档复测](tests/reports/case-management.md)

## 测试账号

在已生成密码清单的电脑上双击 **查看测试账号.bat**，点对应行的「显示」后可按 Ctrl+C 复制。主办账号沿用原密码。其他测试密码使用当前 Windows 用户加密保存在 `.local/demo-accounts.clixml`，不要分享此文件或提交到 Git。

| 身份 | 账号 | 初始案件权限 |
|---|---|---|
| 主办律师 | `lead` | 可管理初始模拟案件，可建案 |
| 协办律师 | `counsel` | 入组后可读，上传需单独授权 |
| 律师助理 | `assistant` | 入组后可读，上传需单独授权 |
| 律所管理员 | `admin` | 无案件权限 |
| 系统运维 | `ops` | 无案件权限 |
| 接任律师 | `successor` | 可建案和接任主办，初始案不可见 |
| 无权律师（隔离测试） | `observer` | 无案件权限 |

表中为初始状态，每个案件独立判断成员与权限。只有 `lead` 和 `successor` 可以建案。管理员和运维账号没有额外系统权限或专属管理页面。客户不设账号。更换身份前请先退出登录。在其他电脑上初始化时不提供通用密码，可运行 `.\scripts\axis.ps1 password assistant` 为未设置密码的账号单独设密，将 assistant 换成对应账号。重复执行不会覆盖原密码，也不会恢复已撤销的权限。

## 排查

- 连续五次错误密码会限制登录十五分钟。最多同时登录三台设备，空闲满三十分钟或登录满十二小时后重新认证。退出后，多标签页清空旧案。电脑共享使用时务必主动退出，停止服务会保留 Redis 数据。
- 页面提示服务异常时，先运行 `.\scripts\axis.ps1 check` 或重新双击启动。诊断检查数据库事务、临时键到期和私有桶读写。出现 503 时先恢复服务再重试。审计可用错误页请求号在 identity_audit 中核对，日志位于 `.local/workbench.err.log`。
- 网页 17443、API 18080、PostgreSQL 25432、Redis 16379、MinIO 19000 和控制台 19001 均绑定回环地址。端口冲突请先停止案轴再改 `.local/caseaxis.env` 中对应端口。不要删除或分享该文件。请勿将本机版本开放到公网。
- 仅使用案轴专用 Docker 项目 caseaxis-poc。停止时不会退出 Docker Desktop 或清理其他项目。若 Docker 引擎无法启动，请打开 Docker Desktop 查看状态后重试。
- 所有脚本由当前 Windows 用户在本地运行，不需要修改系统执行策略。若组织策略禁止运行脚本，请联系管理员。

## 开发环境首次安装

已配置好的电脑无需重复安装。新机器需要 Node 24、npm 11、Python 3.12、uv、Docker Desktop（Linux 容器及 Compose）及用于自动化测试的 Chrome。在工程根目录运行下列命令。

~~~powershell
.\scripts\axis.ps1 init
Get-PfxCertificate .local\localhost.cer | Format-List Subject,Thumbprint,NotAfter
~~~

核对本机生成的 CaseAxis localhost 服务器证书后，执行下一条命令，将该非 CA 证书加入当前用户信任库。证书只用于 localhost 与 127.0.0.1，有效期 90 天。完成后双击启动脚本。

~~~powershell
Import-Certificate -FilePath (Resolve-Path .local\localhost.cer) -CertStoreLocation Cert:\CurrentUser\Root
~~~

停用或换证时在 certmgr.msc 中按指纹移除旧证书。过期换证时仅归档 .local 中的 localhost.cer 和 localhost.key，重新初始化并核对新证书。务必保留配置文件和数据卷。

## 验收与开发

[基础工程任务](openspec/changes/archive/2026-12-18-project-foundation/tasks.md) · [简化登录任务](openspec/changes/archive/2026-12-18-simplify-local-login/tasks.md) · [验收与归档复测](tests/reports/simplify-local-login.md) · [接口约定](contracts/api/README.md) · [历史报告](tests/reports/project-foundation.md)

~~~powershell
npm.cmd --prefix apps/web run build
.\scripts\axis.ps1 test
.\scripts\axis.ps1 verify
~~~

test 运行后端、契约和预检测试。verify 加跑真实 Chrome，使用测试数据库、独立 Redis 前缀和临时浏览器配置。下面的全套回归还会创建单独的 Compose 工程，用独立端口、凭据和临时卷演练三个数据容器的停机和恢复。结束后自动清理该测试工程。

~~~powershell
$env:PYTHONPATH="$PWD\apps\business-api;$PWD"
$env:PYTHONUTF8="1"
.\apps\business-api\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --tb=line --show-capture=no tests --live --outages
~~~

数据库升级保留旧账号的哈希和启用状态，旧加密字段不再用于验证，新账号无需动态码密钥。旧版服务不能识别纯密码账号，回退请使用对应版本的备份。
