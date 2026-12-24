# 案轴数据升级与恢复

## v21_cause_packs

日常分支从 v20_strategy 显式升级，v15 演练库禁止迁入。v18 环境先按下方 v19、v20 要求依次办理。停止受理、排空写入和运行，备份配置、数据库与所有原件版本，在独立恢复副本核对原表和权限。正式停机升级另行确认。

1. 隔离库运行 tests/test_cause_packs.py 和 tests/test_cause_packs_ui.py，复验既有文本、确认与换版、原案权限、旧策略失效及重复升级。
2. 在已完成备份、获准停机的 v20 日常库执行下列命令。迁移只增加 rule_pack_event 和 case_rule_profile，业务账号仅能查阅与追加。不会补跑已存案件。

```powershell
$env:PYTHONPATH="$PWD\apps\business-api;$PWD"
& .\apps\business-api\.venv\Scripts\python.exe -c "from database.migrate import migrate; migrate('caseaxis','v21_cause_packs')"
if ($LASTEXITCODE) { throw "案由规则升级未完成" }
& .\apps\business-api\.venv\Scripts\python.exe -m scripts.diagnose
```

3. 重启匹配版本的工作台，核对管理员和主办入口、原案资料及旧要件。保留原有模型开关。异常时停写并核对版本及备份，保留所有新增记录。禁止降低日常库版本、手改版本号或删除历史。物理回退仅限隔离测试库。

## v20_strategy

V0.9 仅从日常分支的 `v19_argument_review` 显式升级。启动脚本不自动迁移。v15 演练库禁止升级到本分支。升级前停止受理，排空写入和在途运行，按 v19 步骤备份数据库、原件及配置，在独立恢复副本中核对版本、原件与授权。

1. 在隔离库运行 `tests/test_strategy_upgrade.py`。核对 v19 已决定的论证、审查和旧表摘要在两次升级后保持一致。四张新表默认空，业务账号只能读和追加。v19 旧库和未开启功能时不显示入口。
2. 获准正式升级后，在工程根目录使用下列命令。只指定单一目标，不执行 `heads`。升级或诊断报错时保持停写并核对备份，不手工修改版本号。

```powershell
$env:PYTHONPATH="$PWD\apps\business-api;$PWD"
& .\apps\business-api\.venv\Scripts\python.exe -c "from database.migrate import migrate; migrate('caseaxis','v20_strategy')"
if ($LASTEXITCODE) { throw "策略比较升级未完成" }
& .\apps\business-api\.venv\Scripts\python.exe -m scripts.diagnose
```

3. 核对原件、审计、论证及历史决定。先在关闭策略入口时验证原工作台，再设置 `CASEAXIS_ARGUMENTS=1` 与 `CASEAXIS_STRATEGIES=1` 重启应用。此操作不授权启动模型、替代主办批准或向外提交。
4. 停用时先关闭 `CASEAXIS_STRATEGIES` 并重启应用，确认新旧标签页重验后均不可再读写策略。保留 v20 兼容服务及全部版本、决定与审计。仅允许没有策略记录的独立测试库物理回退到 v19。已有记录时禁止删表或用旧备份覆盖新记录。

## v19_argument_review

V0.8 仅在日常分支从 `v18_reasoning` 显式升级。隔离演练仍在 `v15_agents`，禁止指定 `heads`。安装新表不授权发起论证、付费、材料外发或历史补跑。默认启动不会迁移至 v19。

1. 暂停新受理和自动派发，核对 `work_attempt` 未结束租约、`ai_outbox` 在途消息、`budget_hold` 待核及预占，等待已受理任务完成，确认无上传及业务写入后停应用。按下节方法备份配置、证书、数据库和原件所有版本，限制读取权限。在隔离恢复副本核对 `alembic_version` 只有 v18，且不存在 `agent_flow`。
2. 在隔离副本将下方库名替换为恢复副本名，升级两次，检查原业务表逐行摘要、要件版本、补证任务、原件版本和 SHA-256 不变。抽测旧入口。新表为空，`caseaxis_app` 不得修改已保存的快照、人工稿、事件或决定。v19 只扩展 `ai_run` 用途约束和索引，新增论证及庭审记录。SAMPLE 必有样本，PARSING、ARGUMENT、PRACTICE 不得有样本。不得用旧版调度器消费新任务。
3. 演练通过后另行确认正式升级，核对停写及备份仍有效。在主工程目录执行以下命令。失败时先查版本及错误原因，切勿手工修改版本号。

```powershell
$env:PYTHONPATH="$PWD\apps\business-api;$PWD"
& .\apps\business-api\.venv\Scripts\python.exe -c "from database.migrate import migrate; migrate('caseaxis','v19_argument_review')"
if ($LASTEXITCODE) { throw "日常论证升级未完成" }
& .\apps\business-api\.venv\Scripts\python.exe -m scripts.diagnose
```

4. 重复核对原业务表、原件及 `agent_flow` 隔离情况。在功能关闭的状态启动兼容服务，验证要件矩阵、旧任务、收件解析。启用前单独核对权限、组件、费率及预算。
5. 停用时先关新受理及外发，停止继续派发，排空或明确取消在途步骤。结果不明的调用按原调用号留待核账，不重发。核账后停论证执行器，保留可读历史、审计和费用。应用回退仅使用兼容 v19 且隔离用途的版本，禁止旧备份覆盖新记录。物理降级仅用于一次性隔离空测试库。

## v18_reasoning

日常库支持从 `v14_legal`、`v16_mining` 或 `v17_fact_link` 显式升至 `v18_reasoning`。Alembic 按顺序执行缺少的步骤。演练库继续用 `v15_agents`，不得安装日常分支或使用 `heads`。默认桌面启动不负责这次升级。

1. 确认没有在途上传、解析、挖掘或其他写操作，停止日常应用，保留 PostgreSQL、Redis、MinIO。受限本机备份配置和证书、数据库自定义归档、原件各版本，核对版本号、字节数和 SHA-256。备份不得提交到 Git。
2. 用 pg_restore 在新建的专用隔离库恢复，比较所有原表逐行汇总摘要。先在此副本按顺序演练升级并重复执行，复核原表、新表、外键和原件。v16 新增三张挖掘表，v17 新增 mining_fact_link 及复核定位约束，v18 新增 reasoning_element、reasoning_version、reasoning_basis。无历史回填或分析任务。
3. 演练通过并确认日常库仍停写、版本和备份一致后，在主工程目录执行以下命令。中途失败先核对当前版本再决定是否重试。

```powershell
$env:PYTHONPATH="$PWD\apps\business-api;$PWD"
& .\apps\business-api\.venv\Scripts\python.exe -c "from database.migrate import migrate; migrate('caseaxis','v18_reasoning')"
if ($LASTEXITCODE) { throw "日常升级未完成" }
& .\apps\business-api\.venv\Scripts\python.exe -m scripts.diagnose
```

4. 再次核对原表摘要、备份原件与对象版本，确认日常库没有 agent_flow，演练库没有 mining_run。重启应用并刷新网页，核对在任主办的「证据管理 → 证据挖掘」和「法律研究 → 要件矩阵」。
5. 若新版应用需停用，暂停新受理，保留案件、复核记录、任务和审计，使用兼容当前库版本的程序恢复。禁止用旧快照覆盖新增记录或物理降级日常库。恢复副本中的案件数据同样受控，核验结束后只清理本次新建的临时库。

## v16_mining

日常挖掘与 v15_agents 独立演练均从 v14_legal 分出。禁止将两套结构装入同一库。请显式指定升级目标，避免使用 Alembic 的 `head` 或 `heads`。日常工作台继续支持未启用挖掘的 v14，默认启动不会代为升级。

1. 核对当前版本为 v14_legal，没有在途工作，暂停写入。备份数据库、配置和原件，先在临时隔离库恢复并演练。升级前后比较业务表摘要与原件哈希、版本。此迁移只新增 mining_run、mining_branch、mining_review 和索引、权限，不更改原表，不发起分析。
2. 确认需要启用后，在主工程根目录的 PowerShell 中执行下列命令。保持数据库服务可用。

```powershell
$env:PYTHONPATH="$PWD\apps\business-api;$PWD"
.\apps\business-api\.venv\Scripts\python.exe -c "from database.migrate import migrate; migrate('caseaxis', 'v16_mining')"
.\apps\business-api\.venv\Scripts\python.exe -m scripts.diagnose
```

3. 重启工作台，主办可见「证据管理 → 证据挖掘」。演练入口继续使用独立环境。未启用本机语义模型时可使用规则核对。没有已纳入片段时不允许启动。
4. 迁移事务失败时核对仍为 v14 后再重试。回退应用前先停止新受理，核对在途任务、复核意见与审计并保留 v16 库。只允许在测试库执行降级，禁止用旧备份覆盖新增业务记录。

## V0.6-3 演练专用 v15_agents

仅在独立 AxisLab 工作树、全新数据卷和 caseaxis_test_ 隔离库执行。日常库继续使用原版本，迁移会拒绝在日常库安装 v15。先按 [演练环境](../apps/ai-service/演练环境.md) 准备独立配置。使用 `python -m pytest -q tests/test_agent_flow.py`（工作树 API 虚拟环境）在随机库构造 v14 业务状态、对比全部原表摘要并验证跨案关联约束。

首次启动由演练服务依次执行版本升级、专用检查点建表和演练种子初始化。运行上下文、分支、事件、审核与证据包均需指向对应任务。演练用 SIM 账户，不参与人民币和法宝积分余额。检查点、线程和消费序号不能从日常库复用。

回退时停止本演练工作台与调度进程，核对预占、待核回执和未完成分支。保留工作树、队列、卷与检查点，恢复兼容程序后重放未完成事件。存在运行或意见时禁止直接降级覆盖。仅在临时空白测试库可演练结构回退。

在工程根目录操作。先暂停案轴网页与 API 写入，保留 Docker 数据卷。仅对案轴专用库执行备份与升级，备份只保存在本机受控位置，绝不提交到 Git。

1. 使用 PostgreSQL 17 的 pg_dump 自定义格式备份 caseaxis。用 pg_restore --list 核查目录，并在独立空库演练恢复，核对账号、案件、成员状态和身份审计数量。保留同版本代码及本机配置。
2. 在隔离测试库执行 `tests/test_case_upgrade.py`、`tests/test_case_constraints.py` 和 `tests/test_schema.py`。v3 样本含 7 个账号、1 宗旧案、1 条失效成员关系和 7 条初始身份审计。比对 ID、旧案号、类型及原密码可用性。可在尚无新业务数据的隔离样本演练 v4 降级和再升级。
3. 保持依赖启动，按运行说明执行 `.\scripts\axis.ps1 up`。脚本升级至 `v4_case_management` 并运行诊断。若升级事务失败，保持停写，排查无法映射的成员职务或异常关联。不要通过重新分配权限、删除卷或覆盖种子来修复。异常缺主办的旧案不可写。
4. 启动前后端，运行 `.\scripts\axis.ps1 check`。复核七个身份、旧案、已撤权限，并以新建测试案验证。原应用账号仅需新增案件和成员指定写入权限、授权状态更新、编号序列使用与审计追加。

已有 V0.2 写入时禁止直接降级。先停写、备份现状，保留新增表和数据，优先在兼容版本修复。恢复旧备份前必须核对增量数据处理范围，并使用对应的只读程序、配置和迁移版本在隔离库确认。不得用升级前快照直接覆盖新增数据。

## V0.3 收件依赖

启动时向已有本机配置追加独立随机收件凭据，保留旧值。使用原有启动流程建立 caseaxis-stage、caseaxis-vault 与 caseaxis-lab 私有桶。探测桶与案件分开。在工程根目录设置 README 的 PYTHONPATH 后用 `.\apps\business-api\.venv\Scripts\python.exe -m scripts.check_intake` 单独验证收件。仅在 Defender 本机防护可用、签名可用、云报告关闭时尝试离线检查，不调整系统防护策略。缺少组件、超时或无法确认结果时保持待安全检查，诊断未通过时不得声明原件回查通过。

### 迁移 v4 到 v6

在停写窗口先备份数据库、本地配置及对象版本，恢复到隔离副本。先验证 v4 的七个登录身份、旧案、在任和暂停授权以及审计，再执行 `.\scripts\axis.ps1 up`。v5 建立收件与分片，v6 建立文件、核对记录和持久检查任务，保留原按案授权并限制旧授权为 L1、L2。可重复升级。用 `tests/test_intake_schema.py` 核查同案外键、历史保护和往返。仅在没有新增收件、细分授权和任务的隔离库允许用 Alembic 演练回退到 v4 后再升级。

若 V0.3 已产生数据，暂停写入与后台检查，保存数据库、存储对象的精确版本和待处理事件。不得用旧应用或旧备份覆盖新增数据，采用兼容修复，在副本核对回执、权限、原件及校验和后再恢复服务。

## V0.4 整理与核验

升级先备份 PostgreSQL 和私有桶原件版本清单，隔离恢复后核对账号、案件、授权、接收记录及哈希。v7_library 扩充可授权动作，既有授权不变。原件经核对后仍需单独整理。锚点和版本只追加，接收项与文件版本必须相符。有派生记录时保留新库和封锁联动，关闭新入口和写操作，不对生产数据做 downgrade。先在独立空库做往返测试。

v8_facts 新增主体、双时间、命题、断言、用途、事实和评估历史。同命题在用版本唯一，金额按分保存，正反依据指向具体断言和原条目版本。v9_origins 按命题和维度分别保存来源组及成员快照，人工冲突按初始问题去重。两个迁移都不为旧案生成候选或确认结论。升级后核对 alembic_version 为 v9_origins。

### 2026-12-19 验收修订

保留 v9_origins 已创建的独立版本表 `manual_issue`。同一个冲突按 `chain_id` 串联，处理时追加版本，原状态与理由保留在当时的版本里。关联证据变化通过 `org_impact` 提示当前需要重新核查。材料及草稿使用 `review_revision`。本轮修订没有新增迁移，已有 v9 库无需重建、回填或转移数据。

## V0.5 AI 基础设施

升级前暂停写入，在隔离副本复核版本、账号、案件、授权、文件版本、原件哈希及扫描事件。先按上述流程升级到 v9，再迁移至 `v10_ai`。新表保存独立的合成运行、工作单元、租约、发件箱、调用、费用与探测批次。迁移不读取历史原件，不向扫描队列投递消息，不自动创建、分配或提高真实预算。测试命令使用专属数据库，不能把测试命令的成功当作桌面数据库升级完成。

回退优先停止新调度并冻结在途状态，核对已发送调用和待核费用，保留新表与流水，恢复兼容业务版本。不得清空 RabbitMQ 卷重置额度。降级只在一次性隔离库演练，使用 `tests/test_schema.py` 与 `tests/test_org_upgrade.py` 验证回退与再升级。旧数据存在时禁止将生产库回退到 base。


## v14_legal

v14 依赖 v13，新增个人检索记录 legal_request、独立赠分事件 legal_point_event 和版本化引用 legal_citation。默认迁移目标仍是 v11。日常库升级需另行安排停写、备份和恢复核验。不要对日常库运行测试库降级命令。

在已启动依赖且装好项目依赖的本机，从项目根目录验证随机隔离库。脚本生成合成原件并升级 v13 至 v14，对比原件版本、内容摘要、案件与人民币账本。浏览器测试不接入真实账户。

```powershell
$env:PYTHONPATH="$PWD\apps\business-api;$PWD"
$env:PYTHONUTF8="1"
& .\apps\business-api\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --live tests/test_legal_upgrade.py tests/test_legal_browser.py
```

升级日常库前先停写，备份配置、数据库和原件版本。在临时库恢复并演练 v11 至 v14 升级，核对所有原表的数据摘要和新增空表。确认后用 `database.migrate.migrate("caseaxis", "v14_legal")` 指定目标版本，复核历史数据和原件。重复执行默认启动不回退 v14。

日常工作台的 `.local/legal.enabled` 文件会在后端未显式设置环境变量时启用个人绑定。停用时将该文件改名并移除环境变量，或显式设置 `CASEAXIS_LEGAL_MCP=disabled`，重启工作台后仅提供本地预览与公开来源登记。开启方式和个人解除绑定见[操作指南](../apps/web/法律检索操作指南.md)。未发预览须重新检查授权。保留已有记录，待对账请求按[回执流程](../contracts/api/legal.md#回执与对账)处理。关闭工作台开关不撤销法宝控制台的令牌。

## v13_retrieval

依赖 v12_semantic。先按原流程准备应用、隔离数据库、解析环境和本地 BGE-M3。默认迁移目标保持 v11_parsing。下列命令只在随机测试库演练，不能替换为日常数据库。v13 新增 retrieval_job、retrieval_window、retrieval_pack 及来源、解析、版本和决定触发器，不回扫旧案。

```powershell
.\scripts\retrieval.ps1 up
.\scripts\retrieval.ps1 status
$env:PYTHONPATH="$PWD\apps\business-api;$PWD"
$env:PYTHONUTF8="1"
$env:CASEAXIS_TEST_RETRIEVAL="1"
& .\apps\business-api\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --live tests/test_retrieval.py tests/test_retrieval_scope.py tests/test_retrieval_lifecycle.py tests/test_retrieval_upgrade.py tests/test_retrieval_formats.py tests/test_retrieval_browser.py tests/test_retrieval_vector.py
Remove-Item Env:CASEAXIS_TEST_RETRIEVAL
.\scripts\retrieval.ps1 stop
```

独立 Compose 卷和本地凭据 .local/retrieval.key 需一起保留，禁止提交。Milvus 只绑定 127.0.0.1 的 19539 端口。停 Milvus 保留卷，语义路降级。要完全停用，停止隔离应用进程，切回原 v11/v12 应用与原库。保留 v13 库供历史回查，禁止对日常库降级、删卷或回滚数据。空库回退仅允许 caseaxis_test_ 前缀的临时库。

## V0.5 语义授权 v12_semantic（仅隔离演练）

旧库的语义设置接口在主办核权后返回 503，本地解析不依赖该接口。请仅在隔离环境演练。

默认迁移目标仍为 `v11_parsing`。在仓库根目录按测试环境配置运行下列命令，测试仅对随机临时库显式执行 `migrate(space[0], "v12_semantic")`。新增 `semantic_policy`、`semantic_job`、`semantic_candidate` 及解析输入组合唯一约束。迁移不授权、不补跑旧件，也不切换桌面用户库。

```powershell
$env:PYTHONPATH="$PWD\apps\business-api;$PWD"
$env:PYTHONUTF8="1"
$testTemp = Join-Path ([IO.Path]::GetTempPath()) ("caseaxis-" + [Guid]::NewGuid().ToString("N"))
& .\apps\business-api\.venv\Scripts\python.exe -m pytest -q --basetemp "$testTemp" tests/test_workflow_local.py tests/test_semantic_budget.py tests/test_semantic_review.py --live
```

新建律所和案件预算账户的额度默认为零。任务额度默认也为零，只有混合部署中经主办授权后符合条件的 L1 新件才按单件上限设置任务额度。每案 10 元和单件 1 元是默认限额，修改设置不会提高律所或案件账户余额。测试只在临时库内写入演练额度。业务付费须另行核准。详见[授权与费用契约](../contracts/api/workflow-semantic.md)。

用 `test_workflow_local.py` 核对存量证据。从 v11 生成正式条目后升级，切换案件授权、重放旧解析完成事件，关闭并恢复本地解析。逐次核对引用、原件 SHA-256 和新任务数。模拟网关只用于判断是否发生出站尝试，用户库切换及真实付费须单独验收。

停用时先关闭按案授权，待核费用仍计入占用。保留预占与授权记录，核对账本和历史引用后才可恢复。演练结束由测试夹具清理临时库，禁止用降级脚本删除生产账本。

## V0.5 材料解析 v11_parsing

交付开关为 CASEAXIS_PARSING。桌面库默认关闭，专用探测、自检、实验库禁止受理业务解析。自动化测试使用新建的 caseaxis_test_ 隔离库，消息和对象前缀均带独立库名。本轮不迁移现有桌面数据或专用账本。

1. 升级前依据本文已有步骤备份数据库和原件，核对恢复副本中的账号、授权、原始摘要、已确认事实和预算流水。先在可回收的测试库演练。未使用解析功能时仍可查阅历史。
2. 新版本迁移保留 v10_ai 的合成任务，原行的 purpose 为 SAMPLE。业务行 purpose 为 PARSING，sample 为空。parse_input 固定案件、收件、文件、来源决定和处理版本。原页码框不重写。结构化位置及媒体范围另存 location，机器来源必须绑定生效工作结果。旧的人工作者继续保留。
3. 在隔离环境安装并实测 [文档工具](../apps/document-parser/README.md) 和 [媒体工具](../apps/media-parser/)。设置 CASEAXIS_PARSING=1 后重新启动该环境的服务。先核对一件可确定原文的合成文件。核对本地费用、原件摘要及原角色权限。历史收件不会自动排队。
4. 回退时停止当前解析工作进程并关闭开关，检查在途投递、租约和计量。已完成的内容及决定保存在原库。使用包含 v11 读取支持、关闭新受理的版本查阅，勿在旧结构客户端上改写新地点。恢复前复核原件权限。已开始的本地分片可在恢复并重新核权后按过期租约处理。
5. 仅演练库且从未受理过业务解析时允许物理降回 v10_ai。已有业务批次的数据库不得通过删除记录或降级回退。使用 tests/test_ai_continuity.py 验证升级、保持历史、关闭开关、兼容回退和再升级。

## v22_parse_routes

仅适用日常分支 v21_cause_packs。按现有升级流程保留可恢复的备份，排空解析写入，在独立副本先验证，勿应用到 v15 演练库。迁移解除 parse_batch 仅本地约束，增加只追加的 parse_dispatch 表，不改写任何已有任务及原件。仓库根目录使用业务环境执行以下命令。

```powershell
$env:PYTHONPATH="$PWD\apps\business-api;$PWD"
& .\apps\business-api\.venv\Scripts\python.exe -c "from database.migrate import migrate; migrate('caseaxis','v22_parse_routes')"
```

旧库自动隐藏云端选项。升级后仍需单独登记供应商、案件及额度。停用外发时移除允许项并重启业务进程。
