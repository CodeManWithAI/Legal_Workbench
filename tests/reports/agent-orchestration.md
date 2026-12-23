# V0.6-3 智能体调度演练验收

2026-12-23，用户试用后反馈「效果是比较直观的」，确认 V0.6-3 产品验收通过，并同意提交、合并和统一工作台集成。验收范围为独立环境的运行、专项决定和复核体验。真实卷宗六路挖掘及本次新增的日常工作台入口不计入原验收结果。

## 独立演练原始记录

2026-12-22。独立工作树 `D:\Law_project\AxisLab`，分支 `feature/agent-orchestration`，基线 `2632963`。日常工作树与本次演练分离。未合并、推送、归档或升级日常数据库。

## 可以验收的内容

打开[独立演练工作台](https://127.0.0.1:18443/login)，按[首次登记说明](../../apps/ai-service/演练环境.md)在本机为演练主办 lead 设置独立密码。选择合成案件 YH-2026-001，在「智能体演练」进入「智能体运行」，按[操作指南](../../apps/web/智能体运行操作指南.md)新建运行。历史中含开发期间的失败、取消及部分完成记录。用新运行编号核对每次操作。

Python 3.12、LangGraph 1.3.5、PostgreSQL 检查点包 3.3.0。数据库 caseaxis_test_agent_lab 使用 v15_agents，独立消息项目 caseaxis-agent-bus，数据项目 caseaxis-agent-lab。先以两槽启动，随后重启调度进程并用八槽复验。工作台 18443、API 18480，调度侧心跳 2/2，PostgreSQL、Redis、MinIO 在运行。按本地证书验证 HTTPS，登录页和初始化接口返回 200，未登录查询运行返回 401。系统证书信任保持原状。

图、数据库、消息代理、工作进程、会话、审计和浏览器交互实际运行。判断使用固定合成素材和离线响应。登记 6 类角色、38 项技能和 16 项工具契约，启用范围见[接口说明](../../contracts/api/agent-runs.md)。此次没有读取真实案件、调用外部模型或使用北大法宝积分。法律判断、检索召回率、真实模型质量、真实计价和长时间负载不在验收结论内。

## 队列结果

|情景|最终记录|已结算 SIM|剩余预占|专项|
|---|---|---:|---:|---|
|主办批准|REVIEW / SUCCEEDED，8/8|8|0|1 批 2 项|
|两路完成后提前触发截止|REVIEW / PARTIAL_SUCCESS，2/6|2|0|无|
|两路完成后主办取消|INITIAL / CANCELLED，2/6|2|0|无|

中断脚本仅推迟本次新建运行的四份待发记录，另两份经真实消息队列完成。正常运行逐个核对八条模拟调用、八个不同结算调用编号、一次专项事件。三次运行均无新增人民币或法宝积分流水。早期调试遇到离线网关缺少图像依赖，补齐锁定环境后两槽和八槽复跑均通过。早期调试记录沿用旧模拟账本，最终验证使用独立 SIM 账户。未删除历史。

合成借条 50 万元、回单 45 万元，C05 校验差额 5 万元并保留原文定位，其他付款渠道保留为待核假设。例外组合中 C03 已查无命中，C10 缺少必要输入，篡改差额的 C05 未通过质量校验，其余合格结果可查看。未满足条件不生成专项，律师退回不重启运行，复核不写入案件事实。

未收到回执和未开始执行分别计量。故障注入中已执行未回执的单位计入待核并保留预占，未开始的单位释放。截止后仅在原租约内、等待专项决定且仍获授权的有效回执可以刷新清单并使旧确认失效。决定锁定后只留计量记录。初测发现迟到结果未刷新、单项撤回仍进入调用，已改正并回归。跨进程测试在图暂停后强制退出并重建进程。另在图已提交、业务事务回滚时重放，检查不会加派或重复结算。

## 并发实测

临时 PostgreSQL 库的真实调度与合成回执。两槽时 C03 占用一个槽，其余五项按序使用另一个。八槽时两案竞争首轮 4+4，第三案加入后四个独立事务争最后一槽，只有一个获得，最终 4+1+3。申请 16 槽也不能突破 8。下表按各案首项就绪起算毫秒，四个数依次为就绪、入队、开始和完成。测试可用 `-s` 输出当次时间，此表不作为吞吐量承诺。

|槽数与案件|C03|C04|C05|C06|C10|C11|
|---|---|---|---|---|---|---|
|2 A|0/154/330/1612|15/176/423/524|21/198/630/712|27/215/843/950|33/234/1073/1173|44/255/1318/1457|
|8 A|0/1080/1493/5522|12/1119/1661/5801|23/1141/1829/6046|36/1169/1993/6280|44/1188/7603/7700|54/1210/7881/8018|
|8 B|0/358/690/5626|14/381/883/3265|26/405/1019/2511|42/424/1175/1330|56/445/1518/1725|68/463/1933/2140|
|8 C|0/204/471/2027|11/301/504/2413|22/325/583/2747|32/349/3468/3634|43/367/3788/3918|58/386/4066/4383|

## 验证批次

各批次有交集，不累计为去重总数。下列最终运行均为零失败。

|批次|结果|耗时|
|---|---|---|
|全部 test_agent 文件，含两条真实 Chrome 路径|50 通过，0 跳过|170.69 秒|
|计量、调度、存储、AI 接口、契约、检索、升级和收件解析|47 通过，3 跳过|138.96 秒|
|开启 live 后复验本案权限、法律检索升级、连续性、收件与解析结构、原 AI 和法律检索页面|14 通过，0 跳过|182.48 秒|
|早一轮工作台、案件页面、AI、法律检索与升级联验|16 通过|249.28 秒|
|早一轮智能体、本案检索、解析混合联验|9 通过，2 跳过|117.11 秒|
|OpenSpec 全量严格校验|19 通过|未单计|
|TypeScript 与 Vite|构建通过，66 个模块|Vite 1.38 秒|

非 live 批次跳过的本案范围与法律检索升级用例已在 live 批次通过。本机演练未启动独立 Milvus 和本地解析服务，依赖它们的本案向量检索页面、真实解析用例仍跳过。权限、数据结构和法律检索浏览器回归不替代这两项。没有运行整个仓库全部测试。浏览器侧验证断网重连、刷新、重复乱序事件、跳号、切案、退出、交接、批准、跳过、取消和复核重试。输入缺失、空命中等异常组合在后端注入验证。

## 复验命令

仅在已按演练说明配置的 AxisLab 中执行。测试使用随机临时库。队列检查会在演练库新增三次合成运行，消耗 12 个模拟单位，重复运行受每案额度限制。

```powershell
Set-Location D:\Law_project\AxisLab
.\scripts\agent_lab.ps1 status
$env:PYTHONPATH="$PWD\apps\business-api;$PWD"
$env:PYTHONUTF8="1"
$env:CASEAXIS_TEST_LOCAL_CERT="1"
$py=".\apps\business-api\.venv\Scripts\python.exe"
$agentTests=(Get-ChildItem tests/test_agent*.py).FullName
& $py -m pytest -q -p no:cacheprovider --live -rs $agentTests
& $py -m pytest -q -p no:cacheprovider -rs tests/test_ai_billing.py tests/test_ai_dispatch.py tests/test_ai_storage.py tests/test_ai_web_api.py tests/test_contract.py tests/test_retrieval_scope.py tests/test_legal_upgrade.py tests/test_retrieval_upgrade.py tests/test_intake_schema.py tests/test_parsing_schema.py tests/test_parsing.py
& $py -m pytest -q -p no:cacheprovider --live -rs tests/test_retrieval_scope.py tests/test_legal_upgrade.py tests/test_ai_continuity.py tests/test_intake_schema.py tests/test_parsing_schema.py tests/test_ai_web_browser.py tests/test_legal_browser.py
npm.cmd --prefix apps/web run build
openspec.cmd validate --all --strict
$env:CASEAXIS_AGENT_LAB="1"
$env:CASEAXIS_AI_FIXTURES="1"
& $py -m scripts.agent_check --interruptions
```
