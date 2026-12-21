# V0.5 业务解析进程中断与恢复

2026-12-21 在 Windows 上运行 [独立进程中断用例](../test_parsing_restart.py)，1 项通过，耗时 99.37 秒。使用两页合成 PDF、真实收件扫描、本地 PDF 解析器、独立 PostgreSQL 测试库和按库名隔离的私有对象路径。仅终止测试本身创建、只处理该测试库的工作进程。

| 时点 | 实测结果 |
| --- | --- |
| 受理 | 主办核对来源后提交本地解析批次，接口返回 202。同一键重放返回相同回执。探测及第 1 页各提交一次。 |
| 提交前中断 | 独立进程完成第 2 页解析并执行结果写入，在提交事务前经管道通知测试端。测试端终止该进程并等待其非正常退出。复查仅有探测及第 1 页两份结果，任务仍在运行，第 2 页的尝试保留为 `STARTED`。 |
| 权限与审计 | 同一案件中没有阅卷权限的助理请求详情得到 403。以响应中的请求标识查询 `case_audit`，唯一对应事件为 `parse_detail`、`deny`。主办仍可看到原有第 1 页。 |
| 租约恢复 | 45 秒租约有效期内无法重复领取。按数据库报告的剩余时长等待自然到期，未改写时钟或租约。新进程仅接收测试库名，自行领取任务并重新从私有存储读取该版本。第 2 页首次尝试以 `TIMEOUT` 结束且无结果，第二次成功。 |
| 迟到回调 | 原租约续期和原解析输出重放均返回拒绝，队列无多余任务。最终任务为 `SUCCEEDED`，仅有两页。第 1 页内容、标识及复核记录未变，第 2 页正文及页码正确。主办再次调取原件，逐字节及 SHA-256 比对通过。 |
| 计量 | 探测、第 1 页、第 2 页中断、第 2 页重试共计 4 次本地调用。成功页用量为 2 页，费用合计 0 元，未产生云端调用记录。 |

本次故障点位于业务工作进程的结果事务中。独立解析子进程此时已退出。数据库、缓存、对象存储和桌面实例全程保留，未演练共享容器停机、主机断电或磁盘损坏。服务端请求使用独立登录会话，无浏览器依赖。

另复跑四项边界回归，4 项通过，耗时 51.15 秒。它们使用合成收件并替代系统扫描。其中 `test_snapshot` 通过测试 SQL 提前令租约过期。上表中的真实中断、原件重读及自然过期有单独证据。

| 用例 | 核查结果 |
| --- | --- |
| [test_late](../test_parsing.py) | 来源退回后拒绝迟到结果，任务阻断且无解析单元。 |
| [test_switch_and_transfer](../test_parsing_controls.py) | 跨律所请求 404。交接后原主办不能查旧任务，新主办看到阻断状态，旧租约无法写入。 |
| [test_chat_cross_case](../test_parsing_permissions.py) | 微信导出引用外案附件时产生问题提示，响应不含外案附件标识。 |
| [test_snapshot](../test_parsing_schema.py) | 过期重领只生效一次，跨案关联写入受数据库约束，过期临时工作目录被清理。 |

## 另行运行的容器停服用例

[恢复模块](../test_recovery.py) 另建名为 caseaxis-recovery- 加随机编号的 Docker 项目，使用独立凭据、端口及数据卷。明确启用 --outages 后，两个用例全部通过，耗时 82.35 秒。测试逐个中断和恢复 PostgreSQL、Redis 与 MinIO。服务中断时核对请求状态、访问限制和回执，恢复后复核登录、案件、授权、审计、存储摘要与原件字节。退出时仅清理该临时项目。演示实例及桌面工作台不参与。

## 复现

在已准备收件环境、本地解析器并运行数据服务的工程根目录执行以下 PowerShell 命令。测试结束后由测试夹具清理本次临时库和对象。验收时应看到 1 项通过，跳过不计通过。

```powershell
$env:PYTHONPATH = "$PWD\apps\business-api;$PWD"
$env:PYTHONUTF8 = '1'
& .\apps\business-api\.venv\Scripts\python.exe -m pytest -q -s -p no:cacheprovider --tb=short --live tests/test_parsing_restart.py
& .\apps\business-api\.venv\Scripts\python.exe -m pytest -q -s -p no:cacheprovider --tb=short tests/test_parsing.py::test_late tests/test_parsing_controls.py::test_switch_and_transfer tests/test_parsing_permissions.py::test_chat_cross_case tests/test_parsing_schema.py::test_snapshot
```
