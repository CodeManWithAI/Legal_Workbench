# 案轴 CaseAxis V0.4 OpenSpec 验收报告

## V0.4 归档验收 · 2026-12-19

**验收结论为通过。** `evidence-organization` 采用 `spec-driven`。用户已指示在 OpenSpec 验收通过后归档。本次仅核对 V0.4 人工证据整理范围，仍使用原有密码登录和授权机制。

| 维度 | 核对结果 |
| --- | --- |
| 完整性 | 4 类共 10 份变更文件可读，35/35 项任务完成。7 份增量规范新增 18 条要求、38 个场景，无删除或改名 |
| 正确性 | 18/18 条要求均有实现，38/38 个场景均有代码和测试或专项演练依据。逐项依据见文末初验表，本次修订后的定位见下表 |
| 一致性 | 已对照提案、设计、增量规范、原有权限与原件读取约束、事务处理、迁移和测试。沿用现有工程结构及前端原型，原型文件 27/27 摘要一致 |

四项初验意见均已关闭。本次复核未发现严重问题、警告或额外建议。下文的初验保留意见为当时记录。

| 项目 | 本次确认的实现和验证位置 |
| --- | --- |
| 冲突原决定 | `origins.py:203`、`Origins.tsx:283`、`test_org_acceptance.py:17` |
| 引用审计 | `Library.tsx:173`、`library.py:425-463`、`organization.py:250-282`、`test_org_drafts.py:32` |
| PostgreSQL 检索 | `library.py:16-70`、`organization_search.py:81-120`、`test_org_search.py:12`、`test_org_ui.py:15` |
| 冲突版本表 | `v9_origins.py:32-38`、`organization.py:26`、`origins.py:126-209`、`test_org_origins.py:9`、`test_org_upgrade.py:23` |

本次归档前在隔离环境复跑 6 项专项测试，全部通过，耗时 181 秒。覆盖 Chrome 逐次回放与冲突历史、拆分与撤权、PostgreSQL 查询与分页、升级保留旧收件、来源和冲突核查、材料库浏览器操作。修订后 107 项全量回归已在上一轮完成，专项复跑不重复计入总数。前端构建结果沿用同一份代码的修订复测，Ruff 和 OpenSpec 严格校验已重新执行。

### 归档结果

- [变更目录](../../openspec/changes/archive/2026-12-19-evidence-organization/)保留提案、设计、35 项已完成任务、7 份变更规范与元数据。移动后仅调整设计文档中通往收件报告和接口契约的两处相对链接。
- 新建[证据材料库](../../openspec/specs/evidence-library/spec.md)、[事实账本](../../openspec/specs/case-facts/spec.md)、[来源分组](../../openspec/specs/evidence-origins/spec.md)。扩充[案件审计](../../openspec/specs/case-audit/spec.md)、[团队权限](../../openspec/specs/case-team/spec.md)、[案件工作台](../../openspec/specs/case-workbench/spec.md)、[原件管理](../../openspec/specs/evidence-originals/spec.md)。原有要求和场景全部保留。
- 归档前 `openspec.cmd validate --all --strict` 通过 9 项。同步后 `openspec.cmd validate --specs --strict` 和归档后 `openspec.cmd validate --all --strict` 均通过 11 项，正式规范合计 55 条要求、131 个场景。活动变更 0 个。
- 执行范围为验收、正式规范同步和本地归档。未切换桌面服务或升级桌面库。本次归档内容已提交 Git，提交号为 `d892984`，尚未推送时的桌面服务和数据卷保持不变。

---

## 四项验收意见复测 · 2026-12-19

基线 `b675b2d`，以下为本地工作区的修订结果。**W1 至 W4 均已按用户确认的方案处理，专项复测通过。** 当时变更仍待用户验收，最终结果见上方归档验收。下方保留初次验收结论和当时的代码行号。

| 编号 | 处理及复测结果 | 复核入口 |
| --- | --- | --- |
| W1 冲突历史 | 已处理的金额冲突在证据撤销后显示「重新核查」，历史仍显示「律师已处理」。律师再次记录「核查中」只新增一版。接口逐版对比原状态、理由、范围、作者、时间和版本标识，Chrome 核对新旧决定同时可见。 | `origins.py`、`Origins.tsx`、[专项测试](../test_org_acceptance.py) |
| W2 原文回跳 | 在条目、来源、事实、冲突各点击一次，独立库中恰有 4 条对应的成功定位审计，逐条核对引用、条目版本、原文单元和文件版本。已撤销引用仍定位原 PDF 第 2 页并高亮。浏览器收到 503 时不打开画布，重新载入后可重试。服务端审计中断返回 503，撤权后返回 403，两者均不返回原文位置。 | `Library.tsx`、`library.py`、[浏览器复测](../test_org_acceptance.py)、[授权与事务](../test_org_drafts.py) |
| W3 材料检索 | 保留 PostgreSQL 参数化匹配。服务端先确定本案可见原件和版本，数据库按字面检索、组合筛选、分组计数、稳定排序并分页。验证大小写、百分号、下划线、反斜杠、单引号、三页无重复、版本变更后拒绝旧游标、部分授权不显示跨范围条目，以及浏览器检索「投资款」并筛选标签和类型。 | [查询实现](../../apps/business-api/caseaxis/organization_search.py)、[数据库测试](../test_org_search.py)、[材料库测试](../test_org_library.py)、[浏览器测试](../test_org_ui.py) |
| W4 冲突历史存储 | 保留 `v9_origins` 中独立的 `manual_issue`，按版本链追加决定。对齐设计、接口和升级说明。本次修订未增加迁移，现有 V0.4 历史无需搬迁。 | [设计](../../openspec/changes/archive/2026-12-19-evidence-organization/design.md)、[接口](../../contracts/api/organization.md)、[升级](../../database/UPGRADE.md)、[升级测试](../test_org_upgrade.py) |

### 本轮验证范围

- 全量命令为 `python -m pytest -q -rs -p no:cacheprovider --tb=line --show-capture=no tests --live --outages`。**107 项通过，0 失败，0 跳过**，耗时 801.98 秒（约 13 分 22 秒）。专项运行不重复计数。本轮覆盖登录、案件、权限、收件、证据整理、真实浏览器、升级和独立环境的依赖停服恢复。
- 首次编写检索专项时把归并后的原件数当作条目数。用例已分别核实归并前 2 份原件命中、归并后 3 份原件关联 2 个条目，部分授权的账号只看到完整获权的 1 个条目。
- 前端生产构建通过，6 个新增或修改的 Python 文件通过 Ruff，Git 差异检查通过。对照清单，27 个原型文件摘要一致。OpenSpec 当前变更和全量严格校验通过，全量共 9 项。
- 仍按小规模 PoC 运行。工作台依旧加载授权范围内的快照，检索结果经数据库分页后由页面汇总显示。未做大案容量或并发压测。测试使用合成样本、隔离数据库和临时浏览器会话，不升级桌面库。桌面 V0.3 用户试用前需按[升级说明](../../database/UPGRADE.md)备份核验并切换服务。

[用户复核步骤](../../V0.4.md) · [OpenSpec 任务](../../openspec/changes/archive/2026-12-19-evidence-organization/tasks.md)

---

## 初次验收记录（修订前）

2026-12-19 · `evidence-organization` · `spec-driven` · 工作区基线 `71d9fc3` 和本地未提交变更

**验收结论为有保留。** 核心办案流程可演示。OpenSpec 复核没有发现缺失的整项功能，发现 2 项可复现的功能偏差和 2 项设计偏差。建议修复前两项并确认设计取舍后再签收。此报告没有代替用户签收、同步正式规范或归档。

| 维度 | 核对结果 |
| --- | --- |
| 完整性 | 10 份计划文件均可读，30/30 项任务已勾选，无缺失的跟踪文件。7 份变更规范新增 18 条要求，38 个场景，无删除或改名要求 |
| 正确性 | 18/18 条找到实现。16 条符合本轮核对预期，2 条存在细节偏差。38 个场景均有实现与测试证据可查，补充核验发现 2 处原有断言未覆盖的行为，详见 W1、W2 |
| 一致性 | 延续案件授权、现有密码认证、原件只读、服务端事务、版本表和本地预览。检索执行位置与冲突历史存储方式和设计文档不一致，详见 W3、W4 |

## 验收执行

- 使用本机 OpenSpec 2.4.1 随包提供的 `openspec-verify-change` 工作流。项目默认 core 配置未单独启用 verify。读取 `status` 和 `instructions apply`、全部变更文件和现有代码，逐条对照。未改全局配置。
- `openspec.cmd validate evidence-organization --strict` 通过。`openspec.cmd validate --all --strict` 通过 9 项，包括 8 份现有正式规范和 1 个变更。V0.4 尚无归档动作。
- `npm.cmd --prefix apps/web run build`、Ruff 检查的 32 个 Python 文件和 `git diff --check` 通过。对照原型清单的 27 个文件摘要一致。
- 本次一次性运行 `python -m pytest -q -rs -p no:cacheprovider --tb=line --show-capture=no tests --live --outages`，**105 项通过，0 失败，0 跳过**，耗时 1069.87 秒（约 17 分 50 秒）。本轮使用独立测试数据库、临时浏览器会话和专用恢复容器。旧报告中的 105 项结果不与本轮相加。
- 桌面库只读检查仍为 `v6_originals`，7 个账号、2 个案件、0 份收件。测试不写入桌面案件，未中断运行中的桌面版。

### 补充核验

| 演练 | 结果 |
| --- | --- |
| A · 审计中断 | 完成原文核验后模拟三件拆分确认时审计登记失败，返回 503。数据库中条目、条目版本和引用均为 0，恢复后确认成功 |
| B · 差额和信息来源 | 对照 50 万元借条、45 万元回单和关于投资款的聊天。改变依据顺序后重复登记金额差异，仍只有 1 个金额问题。款项性质另成 1 项。保留争议、重启核查和处理完毕均未修改原事实。未知来源计数为 0，强行确认独立被拒绝 |
| C · 旧引用与重新核查 | 撤销条目并重组，相关事实退出工作前提，未受影响的另一事实仍有效。旧引用返回相同原件和原单元，Chrome 显示原 PDF 第 2 页并高亮。对照浏览器与数据记录发现 W1、W2 |

上述演练使用合成材料，独立于 pytest 的统计。截图仅放在本机 `.local/org-acceptance-backlink.png`。PDF.js 提示缺少样例字体 STSongStd-Light，当前浏览器仍能显示中文金额。此处未覆盖其他机器的字体环境。

## 发现与处理建议

**严重问题（CRITICAL）为 0 项。** 没有未勾选任务、整条缺失的实现或残留的删除项。

**警告（WARNING）共 4 项。**

1. **W1 · 重新核查时历史中的原决定显示有误。** 在 `organization.py:183-185`，接口保留 `prior_state`，将当前展示状态置为“重新核查”。`Origins.tsx:237,283` 同时用展示状态渲染历史。Chrome 的 7 条历史里找不到此前的“律师已处理”，而接口仍返回该原状态。应区分当前复核提示与原始决定，历史行展示当时状态，增加“已处理 → 重新核查 → 再处理”前后的界面断言。
2. **W2 · 页面回放无法追溯到具体引用。** `Ledger.tsx:66-69` 和 `Arrangement.tsx:281` 使用已有页面数据跳转。`Preview.tsx:36` 读取原件时会留下文件版本审计，本次浏览器点击新增 1 次原件读取、0 次 `org_locate`。既有 `test_org_workshop.py` 另发接口请求，无法证明浏览器点击产生了引用审计。应让界面在回放时使用 `library.py:514-523` 的精确引用查询，按服务端返回的版本和坐标展示。补测审计失败时不显示目标区域，以及审计成功后记录的具体引用与请求号。
3. **W3 · 检索在应用内执行。** `design.md:38` 规划 PostgreSQL 参数化文字匹配，实际 `organization.py:91-201` 读取案件可见范围，`library.py:15-136` 在 Python 中筛选分页。小样本筛选通过，大案性能没有量化。按设计将匹配与分页下推，或经确认后将小样本内存筛选与容量边界写入方案。
4. **W4 · 冲突历史使用独立版本表。** `design.md:91` 写明复用 `review_revision`。实际 `database/migrations/versions/v9_origins.py:32-38` 建立 `manual_issue`，`origins.py:173-200` 追加各次决定。记录具备版本历史。建议确认是否保留独立表，确认后统一设计与升级说明，避免在验收中直接改表。

额外建议（SUGGESTION）为 0 项。OpenSpec 的核验为技术评估，未发现严重问题，保留上述 4 项警告。已核对任务、要求、实现、场景、设计与代码组织，没有因计划文件缺失而跳过的检查。按 OpenSpec 的技术分级，可带警告进入归档评估。用户验收和归档单独处理。

## 逐项对照

以下按变更规范的顺序核对。后端文件位于 `apps/business-api/caseaxis/`，界面文件位于 `apps/web/src/`，用例位于 `tests/`。行号对应本次验收工作区。每个场景都核对了实现与测试，部分场景合用同一条测试，场景数和测试数分别统计。

| 规范和要求 | 场景核对 | 主要实现 | 测试依据 |
| --- | --- | --- | --- |
| case-audit · 整理与核验可追溯 | 主办追溯、审计失败。浏览器引用追溯见 W2 | `organization.py:250-282`、`operations.py:101` | `test_org_succession.py:12`、`test_org_library.py:138`、专项 A 与 C |
| case-audit · 整理写入可安全重试 | 回执丢失、冲突与故障 | `operations.py:84`、`organization.py:250-282` | `test_org_recovery.py:14`、`test_org_library.py:138-245` |
| case-facts · 原话、命题及依据 | 声称还款与实际还款、双时间与同名 | `ledger.py:49-200`、`Ledger.tsx:57-286` | `test_org_facts.py:45` |
| case-facts · 事实状态与支持情况 | 候选保留、正反依据并存 | `ledger.py:217-254`、`ledger.py:298-316`、`Ledger.tsx:289-464` | `test_org_facts.py:45`、`test_org_workshop.py:125` |
| case-facts · 按版本决定 | 驳回再核、两人并发及助理越权 | `ledger.py:257-295` | `test_org_facts.py:45`、`test_org_schema.py:52` |
| case-facts · 人工核查与影响 | 借条与回单差额、关联更正。历史显示见 W1 | `origins.py:126-204`、`organization.py:48-83`、`Origins.tsx:180-292` | `test_org_origins.py:9`、专项 B 与 C |
| case-team · 草稿与律师授权 | 助理编辑、协办按项决定 | `team.py:203-295`、`Team.tsx:45-362` | `test_org_access.py:29`、`test_org_drafts.py:32` |
| case-team · 逐件核权 | 跨范围归并、撤权与主办交接 | `intake_access.py:45-108`、`organization.py:91-220`、`team.py:310-426` | `test_org_library.py:50`、`test_org_succession.py:12` |
| case-workbench · 材料库入口 | 默认视图与重进、仅上传或旧整理权、换号或失败 | `cases.py:44-63`、`DetailsView.tsx:118-259`、`Library.tsx:36-178` | `test_org_ui.py:15`、`test_org_access.py:29`、`test_org_recovery.py:14` |
| evidence-library · 可见原文检索 | 投资款和标签筛选、受限结果与游标 | `library.py:15-136`、`Library.tsx:125-165` | `test_org_ui.py:127-141`、`test_org_library.py:50` |
| evidence-library · 标注与位置 | 双向定位、越界与样例错配、低清金额校对 | `library.py:139-319`、`Preview.tsx:17-218` | `test_org_samples.py:11`、`test_org_library.py:138`、`test_org_ui.py:144` |
| evidence-library · 纳入与确认 | 混合审核、未经授权或未通过审核 | `library.py:241-319`、`library.py:387-467` | `test_org_succession.py:12`、`test_org_drafts.py:32` |
| evidence-library · 有序编排 | 三页拆三件、截图归并并保留缺口 | `library.py:322-379`、`Arrangement.tsx:9-328` | `test_org_drafts.py:32`、`test_org_ui.py:15` |
| evidence-library · 确认和撤销 | 撤权与过期草稿、重组后旧引用回放 | `library.py:400-523` | `test_org_drafts.py:32`、专项 C |
| evidence-originals · 来源核对 | 同字节再次交付、来源重核与补正 | `originals.py:58-85`、`organization.py:203-212` | `test_intake_poc.py`、`test_intake_flow.py`、`test_org_library.py:248` |
| evidence-originals · 误传封锁 | 错案封锁后的旧事实、引用、重放 | `originals.py:117-134`、`organization.py:76-201` | `test_org_origins.py:9`、`test_org_library.py:248` |
| evidence-origins · 两类来源各自审核 | 部分确认、缺失路径和错误关联 | `origins.py:20-100`、`Origins.tsx:28-179` | `test_org_origins.py:9`、专项 B |
| evidence-origins · 有效独立来源 | 转述去重、同件和相似提示、分组受影响后复核 | `origins.py:103-123`、`Library.tsx:411-466`、`ledger.py:152-200` | `test_org_origins.py:9`、`test_org_workshop.py:125`、[同字节交付演示](evidence-organization.md) |

报告依据为[开发方案](../../openspec/changes/archive/2026-12-19-evidence-organization/design.md)、[任务](../../openspec/changes/archive/2026-12-19-evidence-organization/tasks.md)、[变更规范](../../openspec/changes/archive/2026-12-19-evidence-organization/specs/)及[上一轮测试记录](evidence-organization.md)。本轮只验收 V0.4 的人工整理范围。模型推断、OCR、语音转写、自动冲突发现、审批和生产负载不在此范围。
