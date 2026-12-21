# 案轴 V0.5 新增材料准入扫描

[检查用例](../test_parsing_scan.py)与[业务收件检查](../../apps/business-api/caseaxis/inspection.py)共用同一个验收入口。只接触本机生成的合成文件。测试中不关闭 Defender、不调整策略、不向模型发送文件。

## 准备与复现

在工程根目录运行。完整测试使用独立的临时数据库、测试对象存储和当前 Windows 账户可用的本机扫描能力。先按文档和[媒体解析器](../../apps/media-parser/README.md)安装说明准备隔离环境、LibreOffice 与合成样本。业务防护要求 Defender 实时服务和防病毒引擎启用，签名不超过七天，云端报告关闭。若检查服务无法确认，系统保留待检状态。

```powershell
$env:PYTHONPATH="$PWD\apps\business-api;$PWD"
$env:PYTHONUTF8="1"
apps/business-api/.venv/Scripts/python.exe -m pytest -p no:cacheprovider tests/test_parsing_scan.py --live -q -rs -s --tb=short --show-capture=no
```

## 结构和故障测试

不传 `--live` 时 13 项结构及故障用例通过，跳过真实扫描用例。用例覆盖 UTF-8、空白、类型错置、JSON 结构和截断、Office 容器缺失或损坏、外部关系标记、MP4 文件头错误。安全接收的未知聊天版本仍需解析器单独确认兼容性。

超时由测试替身注入。操作系统扫描超时、媒体解码工具超时均返回待检，正常 TXT 仍按自身检查结果处理。此组只验证分支逻辑，不计入 Windows Defender 真实扫描数。

## 混合收件样本

两批共 14 件。第一批含正常 TXT、案轴微信 JSON、旧版 DOC、DOCX、XLSX、WAV、MP4，以及错误扩展名、外部关系标记、截断 JSON。第二批含 MP3、M4A、DOC 加密标记和损坏 WAV。原始材料和异常副本均为合成文件。外部关系样本只声明外部模式，无代码、下载地址或真实附件。加密样本只设置旧版 DOC 的加密标志，测试拒绝条件，不验证加密算法或密码操作。

`--live` 通过收件接口提交至独立案件，逐件使用 Windows Defender、Office 结构检查或 FFprobe 和 FFmpeg 处理。检查结果按件核对，只有通过的项可以生成可引用文件版本。扫描不会自动触发解析。

## 2026-12-21 实测结果

本机检查服务可用，防病毒引擎与服务开启，签名年龄 0 天，MAPSReporting 值 0。沙箱未获读取 Defender 状态的权限，真实验收在获准的本机进程内运行。含结构测试和真实混合批次的共 14 项测试全部通过，耗时 159.35 秒。

| 实际收件状态 | 件数 | 判定依据 |
|---|---:|---|
| 正常接收 | 9 | TXT、JSON、DOC、DOCX、XLSX、WAV、MP3、M4A、MP4 各一件 |
| 隔离 | 3 | 错置扩展名返回 FORMAT_RISK，外部关系标记返回 ACTIVE_CONTENT，加密标记返回 ENCRYPTED |
| 处理失败 | 2 | 截断 JSON 和损坏 WAV 分别返回 DAMAGED |

逐件断言 14 次扫描审计、9 份有效原件版本、其余 5 件无可用原件版本，解析运行输入为零。两批使用同一测试案件，没有真实恶意程序、活跃宏或真实卷宗。超时分支单独通过故障注入验证。
