# 案件回收站工程验证

**产品验收通过。** 2026-12-21 用户试用后确认完成验收。范围包括主办移入、回收站查找与恢复、原件及历史保留。功能提交为 `ea0b0f3`。

2026-12-21。使用合成材料、随机隔离库及本机 Chrome。未改动日常案件，未清理原件和历史，未切换日常服务。

## 试用

按[案件管理操作说明](../../case-management-guide.md)创建临时案件。核对案号、取消一次，再确认移入。旧链接应显示案件不可见。到「我的案件 → 回收站」搜索案号后恢复，打开「操作记录」核对移入及恢复记录。

## 结果

- 两组接口与业务回归分别通过 31 项、32 项。覆盖主办、助理、无关律师、案号核对、过期版本、同键重放、跨列表游标、多次移入恢复、任务授权、旧链接及恢复后原件逐字节比对。原件测试用固定结果替代操作系统文件防护，实际走收件、存储和读取。
- Chrome 3 项通过，包含取消、移入、刷新回收站、搜索、恢复、历史、建案编辑和移除成员后的页面。初测查找早期建案事件时只读取了前 20 条，改为在该小样本中读取 100 条。浏览器记录同时显示姓名和动作，改为核对动作所在记录行及其数量。修订后复测通过。
- 前端生产构建、涉及的 Python 文件 Ruff 检查、Git 空白检查、OpenSpec 严格校验 15/15 通过。本轮按影响范围回归，未进行全库压测。已移入案件依赖新版服务的访问判断，不可在有回收记录时直接切回旧服务。

## 复现命令

```powershell
$env:PYTHONPATH="$PWD\apps\business-api;$PWD"
$env:PYTHONUTF8="1"
$py=".\apps\business-api\.venv\Scripts\python.exe"
& $py -m pytest -q -p no:cacheprovider --live tests/test_case_recycle.py tests/test_contract.py tests/test_case_commands.py tests/test_case_team.py tests/test_cases.py tests/test_workflow_local.py tests/test_case_constraints.py tests/test_semantic_budget.py
& $py -m pytest -q -p no:cacheprovider tests/test_ai_dispatch.py tests/test_ai_web_api.py tests/test_ai_billing.py tests/test_workflow_access.py tests/test_org_access.py
& $py -m pytest -q -p no:cacheprovider --live tests/test_case_recycle_ui.py tests/test_case_ui.py::test_create_and_edit tests/test_case_ui.py::test_removed_member_open_page
npm.cmd --prefix apps/web run build
openspec.cmd validate --all --strict
```
