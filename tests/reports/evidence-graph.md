# V0.6-4 证据图谱工程验收

2026-12-23，用户确认从律师核验事实、查看证据图谱到进入要件矩阵的衔接通过验收。详见[七步流程验收记录](case-reasoning.md#用户验收)。以下为此前的隔离工程验证。

2026-12-23，隔离库及合成材料。Neo4j 5.26.28 Community 在本机独立端口 27479 运行。每次事务只发送随机批号、节点和边的序号，查完清除。禁止将待核边用于两跳查证。页面只用 PostgreSQL 当前授权数据解释路径。

| 验证 | 结果 |
|---|---|
| test_evidence_graph.py | 3 项通过，覆盖真实图服务、故障降级、撤权与更正、原文及事实回查 |
| test_evidence_graph_ui.py | Chrome 实测两次通过，分别启用真实图服务和降级。上传合成 PDF，按金额筛选、定位第 2 页、返回、窄屏与授权撤销 |
| test_contract、test_retrieval_scope、test_retrieval、test_retrieval_lifecycle | 8 项通过，复测检索范围、索引与接口 |
| TypeScript 和 Vite | 69 模块构建通过 |

在已配置的主工程启动图服务，设置 `CASEAXIS_TEST_GRAPH=1` 后按仓库测试环境用 pytest 的 `--live` 复测图谱页面。操作见[图谱指南](../../apps/web/证据图谱操作指南.md)。不包含生产压力测试、关系准确率盲评或用户验收。
