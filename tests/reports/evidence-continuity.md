# EW-11 分段与引用试用记录

2026-12-21，开发自测。使用合成输入、临时案件和隔离库。未使用真实案卷，未发起付费请求。下表只统计预标边界，不代表实际办案准确率。

## 预标边界

每类材料有条件与结果、否定与谓语、数字与单位、转述与原话四组。每组连续三处，前两处应连读，第三处出现「另一笔借款」或「另一个问题」应另段。应连而断计误拆，应断而连计误并。逐一比较目录的原文顺序与位置。见[基础样本](../test_continuity.py)和[补充样本](../test_continuity_facts.py)。

| 原单元形式 | 误拆 / 应连 | 误并 / 应断 | 定位及人工操作 |
| --- | --- | --- | --- |
| 原生 PDF | 0 / 4 | 0 / 4 | 页框一致，另用 Chrome 拆开并还原三行高亮 |
| 扫描 PDF | 0 / 4 | 0 / 4 | 页框一致，另用本机 OCR 读取合成扫描页 |
| Word 段落 | 0 / 4 | 0 / 4 | 段号一致，使用结构化输入 |
| TXT | 0 / 4 | 0 / 4 | 行号一致，另走实际解析、核定、纳入和正式条目 |
| 录音 | 0 / 4 | 0 / 4 | 说话人及毫秒区间一致，另用 Chrome 回听合成 WAV |
| 视频转写 | 0 / 4 | 0 / 4 | 说话人及毫秒区间一致，未实播视频 |

另测独立消息、交易、单元格、跨栏、换人、发言交叠、停顿过长、时间缺失与识别中断。音视频的 1500 毫秒间隔在续句依据明确时可接读，标有未覆盖区间时分开。不同文件的重叠聊天仅提出目录归并建议，两份引用全部保留。以上保护用例不计入表内分母。

## 独立操作验证

- [双页 PDF](../test_workflow_paper.py) 的原生和扫描页均得到三处原框、一个阅读段，保留「尚未」和「50万元」风险。Chrome 的 [test_paragraph_overlay](../test_workflow_desktop.py) 实测当前框和两处相邻框，拆开后相邻框消失，还原后恢复，点击第二行定位对应框。
- [回听](../test_workflow_recording.py) 从第二处发言点击整段播放，按 0.650 至 3.550 秒区间回放，后一说话人单独播放 4.300 至 6.350 秒。检验起点误差不超过 0.1 秒、暂停位置误差不超过 0.05 秒。七个时间区间、说话人和文字为手工预标，检验已有转写回放及单独纳入，不评估 ASR。
- [四处正式依据](../test_continuity_facts.py) 核定后组成一个条目，生成附条件、否定两条候选，各有两个原文引用，重复生成新增零条，原核验历史未变。长段在截取展示前判断限定语。上下文缺失、错序和跨文件版本用例均未填金额。
- [目录](../test_directory.py) 检验人工改名、合并、草稿保护与旧引用保留。[事实决定](../test_fact_generation.py) 检验权限、审核、驳回、回滚和重试。上述测试替换离线相似度返回，只验证规则和业务处理。

## 额外发现

桌面 TXT 续办场景首次出现一次误并。「证据说明分为若干部分。」中的「若」被识别成条件，下一行「已核校对说明。」被并入。已排除「若干」并收紧条件结果匹配，在 test_indefinite_quantity_is_not_condition 中单列复测，修复后 Chrome 的 test_guide_resume 复测通过，核对了分段、人工拆开还原、筛选定位、草稿拆并和重新打开。未将这条事后新增用例混入上表。

## 复测

分段、目录和数据库回归共 64 项通过。另分批通过 7 项实测，含 PDF 本机 OCR、Chrome 回听、PDF 高亮、TXT 续办与 3 项正式事实回归。

在工程根目录使用项目虚拟环境和已信任本机 HTTPS 证书的用户。浏览器首次在隔离沙箱内因证书不受信任而未打开，文件检查也曾停在待检。切回本机正常环境后重跑相关用例，未关闭证书校验。

```powershell
$env:PYTHONPATH="$PWD\apps\business-api;$PWD"
$env:PYTHONUTF8="1"
& .\apps\business-api\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --tb=short --show-capture=no tests/test_continuity.py tests/test_continuity_facts.py tests/test_workflow_boundaries.py tests/test_workflow.py tests/test_directory.py
& .\apps\business-api\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --tb=short --show-capture=no --live tests/test_workflow_paper.py tests/test_workflow_recording.py tests/test_workflow_desktop.py::test_paragraph_overlay tests/test_workflow_desktop.py::test_guide_resume tests/test_fact_generation.py
```

单个原单元内部的多事项、隐含转题、口语歧义仍依赖人工核对。未完成真实律师试用，未以此替代全量质量验收。
