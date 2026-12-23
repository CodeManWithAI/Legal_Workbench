# 智能体演练接口

统一工作台在日常 Vite 服务下使用独立前缀 `/agent-lab/api/v1`，只转发到本机演练 API 18480。范围为独立身份、能力开关、固定合成案号查询、下列运行接口及进度、恢复、取消。浏览器演练会话限定在此前缀，日常 API 路径与独立工作台的登录互不替代。日常库不注册演练接口。

仅在 caseaxis_test_ 隔离库、CASEAXIS_AI_FIXTURES=1、CASEAXIS_AGENT_LAB=1 及 v15_agents 结构齐备时可用。只有获准在任主办可见合成计划和本人本任期运行。终端、用户和案件由业务会话核定。登记表见 apps/business-api/caseaxis/agent_catalog.json，工具输入及返回契约见 agent-tools.schema.json。

| 案件路径 /api/v1/cases/{case_id} 下的操作 | 请求 | 成功 |
| --- | --- | --- |
| GET /agent-runs | 无 | 200，计划、签名、来源、运行列表与最新快照 |
| GET /agent-runs/{run_id} | 无 | 200，指定运行与分支覆盖 |
| POST /agent-runs | signature | 202，运行编号、版本、状态 |
| POST /agent-runs/{run_id}/decision | choice 取 approve 或 skip，summary 为所查看的清单摘要 | 200，决定已保存，是否派发以最新快照为准 |
| POST /agent-runs/{run_id}/review | unit_id、decision 取 accept、reject 或 return，reason 为界面列明的理由 | 200，演练审核回执 |
| GET /ai-runs/{run_id}/events | Last-Event-ID 可选 | 200，progress 或 reset 时回查当前快照，access-ended 清除旧视图 |
| POST /ai-runs/{run_id}/cancel 或 resume | 空对象 | 200，取消不可恢复，恢复不会批准专项 |

写操作沿用 CSRF、Idempotency-Key，除启动外携带 If-Match。相同请求返回原回执，冲突返回 409，过期 412，访问越权 404，无会话 401。错误后回查，不自动重新派发。

演练启用 C03、04、05、06、10、11 的固定合成回答，按技能限定 T05 原文、T12 金额和独立 C24/T16 引用检查。其他工具、真实模型和法宝停用。技能依赖登记并检查版本，不宣称各项实际分析质量。初查 6 个模拟单位，专项最多 2 个，最多等待 180 秒后单列未覆盖项，待主办决定不占执行槽。

账户按 SIM 独立记账。budget.used 为已结算，held 为剩余预占，其中含 pending 待核。截止前已开始的调用缺少回执时保留待核。仍在等待专项决定且原租约有效时，符合当前权限、原代次和原输入的迟到初查结果会刷新清单和版本，旧确认返回 412。锁定后只补记用量，不改变清单，不重开运行。

| 身份或状态 | 读取与操作范围 |
| --- | --- |
| 当前获授权主办 | 可预览、启动、查看本人本任期的演练。专项批准和跳过只在 APPROVAL 可选，逐项复核只在 REVIEW 对通过校验的结果开放 |
| 专项额度不足 | 同一主办可取消或请求恢复已批准的决定。服务端复查额度，不能扩大批次 |
| 已取消、已交接或已失权 | 已取消运行不能恢复。旧主办和新主办均不得接续旧授权 |
| 协办、无任务授权的管理员、跨案用户 | 无运行查询及写权限，拒绝请求不显示来源或用量 |
