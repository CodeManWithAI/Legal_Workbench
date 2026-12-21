# 案轴 V0.5 证据整理流程工程验收报告

2026-12-21 · 桌面 Web · [任务清单](../../openspec/changes/evidence-workflow/tasks.md) · [律师操作指南](../../apps/web/证据整理操作指南.md)

**产品验收通过。** 2026-12-21 用户试用后确认通过本轮验收。功能提交为 `0d53db7` 和 `bc2806d`。交付前复测 107 项业务测试通过，网关离线 153 项通过、2 项硬件专项跳过，前端构建通过。用户未提供人工对照计时或独立案件盲评数据，仍保留这两项验证限制。

**开发验证和用户验收分开记录。** 本轮在随机隔离库使用合成材料。桌面默认仍为 v11，本机日常案件和授权未切换。v12 只在隔离库升级演练。未新增模型付费，未向外部服务发送用户材料。

## 验证结果

| 场景 | 实际观察 | 范围与限制 |
| --- | --- | --- |
| EW-A 入口与续办 | 可按材料进度定位，复制旧草稿前先保护人工改名与引用。重新打开后能继续编辑，预览与刷新无写请求 | 部分失败、迟到及失权读取用浏览器路由模拟，另有接口权限回归 |
| EW-B 文书 | 双页合成 PDF 一页文字层、一页扫描，每页 3 行连为一段，保留否定和 50 万元，原框可拆开、还原与回看 | [分材料记录](evidence-continuity.md)列出 6 类输入共 24 处应连、24 处应断，标注集内误拆和误并各 0。另发现「若干」误并，修复后单独复测通过 |
| EW-C 音频 | 7 处发言分为 5 段。Chrome 验证整段回听 0.650～3.550 秒及单人发言 4.300～6.350 秒，旧转写不重跑 | 使用合成 WAV 和预标转写，未据此评估 ASR |
| EW-D 核验负担 | 10 段与 30 段的旧入口分别需 31、91 次点击及 30、90 次填写。集中操作各 2 次点击和 1 次填写。两组共 4 处预设疑点均未卷入批量核验 | [自动化基线](evidence-workflow-self-test.md)只计从解析结果到纳入，不能推算律师节时或真实材料风险召回率 |
| EW-E 整理与确认 | 验证 101 处引用、51 组超限后调整、保存失败续办、跨件聊天拆开再合并、保持人工摘要。主办确认后定位正式条目 | [全案目录](evidence-directory.md)100 份合成解析视图、300 处引用，BGE-M3 参与 100 组，分组分类合计 86.169 秒 |
| EW-F 事实与冲突 | 核对同交易 50 万与 45 万，排除另一交易 60 万。承诺与履行分开核对，正式依据分段缺失时提示上下文待核。候选可回查、手动添加、修改、确认或驳回 | [账本操作](../../case-facts-guide.md)及[复测记录](evidence-workflow-self-test.md)。主办、只读助理分开登录。测试中的金额差异不代表复杂冲突检出率 |
| EW-G 恢复 | 从已有正式引用的 v11 升到 v12，切换授权并重放旧事件，关停及恢复本地解析。旧引用、原件 SHA-256 一致，无新增语义任务或费用。新件 L1 超单件限额只估价，同批 L2 不估价 | [恢复用例](../test_workflow_local.py)使用隔离库和可记录调用的网关替身。未停用日常服务或中断数据容器 |
| EW-H 语义与计费 | [只读回放](../test_semantic_replay.py)核对既有 13 次调用，合计 27,249 微元。修正后 6 批 30 组的分类、片段版本和原话逐条对应 | [原始对照](workflow-semantic.md)首测 29/30，复测 30/30。复测时间与金额 15 个观察点命中 15 个，额外 2 个。使用已知样本，未盲评。计费按回执核算，未对供应商最终账单 |

## 授权、故障与可复核性

主办须在已配置混合处理的 v12 环境按案开启。仅授权后首次解析、分级符合要求的新件可进入辅助流程。默认每案 10 元、每件 1 元，可调整。律所、案件、任务账户均须满足预占，改限额不增加余额。费率不在核准日期、材料不合格或权限失效时停止外发。可继续人工办理。

临时库使用合成网关回执验证自动触发、重复事件、撤权迟到、超时、配置缺失、超额及 L2。确认发出前拒绝时释放本次预占，其他案件余额不变。超时无法判断是否产生费用时保留待核，不自动重发。Chrome 实测两个窗口的设置版本冲突、80% 提示、已覆盖及未覆盖位置回查、预览修订、忽略恢复、撤权后隐藏建议及人工入口。详见[接口与边界](../../contracts/api/workflow-semantic.md)。

全案目录在授权范围内比较同批材料。Flash 的上下文检索限当前文件同一运行内的段落，未将其他文件的内容作为额外外发上下文。超过 800 字的整段留在本机。语义建议不自动纳入证据或确认事实。

## 回归与问题处理

- 前端 TypeScript 和 Vite 构建通过。网关离线套件 153 通过、2 个硬件专项跳过。接口契约、输入、限额、边界 80 项通过。业务语义预算、候选、升级恢复合计 16 项通过，语义设置和复核 Chrome 2 项通过，历史回放 1 项通过。各批次有重叠，不能相加。
- 登录、过期会话、撤权、解析与回查、助理送审、律师决定和用量页等浏览器回归 11 项通过。另有两项多格式实测通过，使用合成 DOCX、XLSX、PDF、聊天 JSON、图片、WAV 和 MP4。MP4 验证从指定位置播放，三处发言合成一段的起止偏差仅以 WAV 实测。
- OpenSpec 严格校验 14/14。新增业务模块与测试通过 Ruff 检查。按项目约定更新仓库外的离线对话文件，原有 187 轮保留，本轮追加 5 轮到 V0.5。记录截至交付前最后一次同步，尚未发出的答复不计入本轮同步。
- 最初沙箱内 Chrome 不信任开发证书，材料检查也受限，改用本机受信任的 Chrome 环境。未降低证书校验要求。主流程 15 项中 14 项首轮通过，续办用例在收件阶段超时。独立复测发现「若干」误并。修复后该用例通过，复测时间 56.89 秒。
- 首次非浏览器套件在并行修改中加载了新旧两个版本的语义模块，另发现两条设置路由漏登和限额兼容问题。首次 272 通过、19 失败、81 跳过。补齐契约，保留可调限额，在新进程重新验证。
- 新进程常规回归 **301 通过、87 按条件跳过、0 失败**，用时 641.33 秒。该轮收集测试后新增的只读回放和配置缺失场景另跑通过。PowerShell 执行策略阻止直接执行 axis.ps1，改用脚本中相同的 Python 环境、独立临时目录及 pytest 参数。浏览器按受影响场景分批运行，未重跑全库 `--live` 或容器中断演练。

## 复现

使用本机已安装的解析组件、Chrome、已信任的开发证书及隔离测试依赖。在仓库根目录执行。默认保留业务云端关闭，历史回放缺少本地合成账本时跳过，不会补发请求。

```powershell
$env:PYTHONPATH="$PWD\apps\business-api;$PWD"
$env:PYTHONUTF8="1"
$py=".\apps\business-api\.venv\Scripts\python.exe"
openspec.cmd validate --all --strict
npm.cmd --prefix apps/web run build
& $py -m pytest -q -p no:cacheprovider --tb=line --show-capture=no tests
& $py -m pytest -q -p no:cacheprovider --live tests/test_workflow_navigation.py tests/test_workflow_desktop.py tests/test_workflow_ui.py tests/test_workflow_paper.py tests/test_workflow_recording.py tests/test_workflow_hints_browser.py tests/test_workflow_local.py tests/test_directory_ui.py tests/test_workflow_baseline.py
& $py -m pytest -q -p no:cacheprovider --live tests/test_semantic_budget.py tests/test_semantic_review.py tests/test_semantic_policy_ui.py tests/test_fact_generation.py tests/test_fact_generation_ui.py
& $py -m pytest -q -p no:cacheprovider --live tests/test_browser.py tests/test_case_ui.py::test_removed_member_open_page tests/test_parsing_ui.py::test_parse_review_and_return tests/test_parsing_ui.py::test_assistant_draft_lawyer_split_and_withdraw tests/test_ai_web_browser.py
& $py -m pytest -q -p no:cacheprovider --live tests/test_parsing_ui.py::test_office_chat_and_pdf tests/test_parsing_ui.py::test_media_jump
& $py -m pytest -q -s -p no:cacheprovider tests/test_semantic_replay.py
& $py -m tests.benchmark_directory
& .\apps\model-gateway\.venv\Scripts\python.exe apps/model-gateway/workflow_eval.py --report
```

## 律师试用

1. 在测试案上传两份首尾重叠的聊天记录和一份来源待核的材料。先看全案目录，检查漏项提示，拆开再合并，改名并逐件核验。
2. 将候选带入编排区保存，刷新后确认摘要和每处原文，主办确认生成正式条目。用一组含「如果」「尚未」的连续原文查看完整限定语。
3. 在事实账本生成候选，先回查原文，再修改、确认或驳回。检查来源分组和冲突核查能否独立进入。用助理身份复核权限。
4. 后续可依据[试用记录表](evidence-directory.md)分别登记新旧操作的实际人工耗时、误拆误并、遗漏和修正量。律师实际节时和独立案件召回率尚未量化。
