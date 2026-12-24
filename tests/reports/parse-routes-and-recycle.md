# 材料解析模式及案件删除入口复测

2026-12-24，Windows 本地。使用独立测试数据库与合成材料。代码处于工作区，未部署外部接口。

## 通过项

- 系统设置在隔离 Chrome 会话中逐个选择并保存四种模式，重载后仍能读回。预览新增逐件引擎、限制说明和同意外发操作。手动选择真实供应商的端到端场景待联验。
- 隔离库执行 v22 两次升级。合成单页 PDF 走收件、核对、受理、任务调度、原件取回、页面渲染、协议测试回执、定位及入库。校验未确认和缺许可拒绝、重新解析后撤销许可不再外发、旧版回看和派发计数。单页 PDF 在 probe 阶段直接产生结果，按第 1 页处理。多页继续按页调度。
- 千问协议测试使用合成流式回执。质量路由测试覆盖敏感线索与置信度变化。外部请求在网络边界替换，未向供应商发送任何内容。该测试不证明供应商真实解析质量、限额或费用。
- Chrome 复测真实收件、批次应用、解析预览、核对原文、助理建议、律师采纳与用量查询。首次收件用例误填批次默认值未应用，修正共用测试操作。沙箱内原件检查未就绪，在获准环境复测通过。退出断言更新为当前账号输入框。
- 案件删除复测覆盖概览、首页、列表、取消、回收站、原链接失效、恢复。接口复测覆盖越权、版本冲突、幂等及历史。复用原有可恢复删除，不清空关联原件。
- 前端 TypeScript 和 Vite 构建、解析专项 Ruff、本轮 OpenSpec 严格校验通过。收件提案的增量标题与元数据格式一同修正。

## 范围

分组运行以下测试，重复执行的用例只计一次。未执行全量后端回归或真实外部服务验收。旧库保持本地，升级步骤见 [数据库说明](../../database/UPGRADE.md)。

```powershell
$env:PYTHONPATH="$PWD\apps\business-api;$PWD"
$env:PYTHONUTF8="1"
$env:CASEAXIS_TEST_LOCAL_CERT="1"
& .\apps\business-api\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --live tests/test_parse_cloud.py tests/test_parse_settings_ui.py tests/test_parsing_schema.py tests/test_parsing.py tests/test_parsing_permissions.py tests/test_parsing_controls.py tests/test_parsing_recovery.py tests/test_case_recycle.py tests/test_case_recycle_ui.py tests/test_intake_ui.py::test_draft tests/test_parsing_ui.py::test_parse_review_and_return
```
