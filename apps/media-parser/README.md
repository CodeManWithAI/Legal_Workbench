# 案轴 V0.5 本机音视频工具

本工具接受业务工作进程按当前授权提供的文件副本和分片名。一次调用只处理一个分片。无下载逻辑、云端凭据或数据库连接，模型和工具均从项目内的 `.local/media-tools` 加载。旧版文件的访问权限、任务租约、重试和账本由业务层管理。

## 安装与恢复

以下命令在仓库根目录的 PowerShell 运行。先按[文档解析器](../document-parser/)说明安装本地识字环境和规则库。安装阶段需要公共依赖下载权限。运行和测试使用本机能力，不会尝试联网补齐权重。

```powershell
uv venv --python 3.12 .local/media-venv
uv pip install --python .local/media-venv/Scripts/python.exe --cache-dir .local/uv-cache -r apps/media-parser/requirements.txt
.local/media-venv/Scripts/python.exe -I apps/media-parser/install.py
.local/media-tools/ffmpeg.exe -version
.local/media-tools/ffprobe.exe -version
```

安装器校验固定 SHA-256 后提取当前平台所需的文件。工具或模型缺失时暂停相应分片，停止试验环境中的相关工作进程，按上述命令重新安装并用合成样本核查。下载包和权重只保留在本机。更新版本需同步校验值、组件版本和样本结果。

| 部件 | 本机验证版本 | 用途 |
|---|---|---|
| FFmpeg、ffprobe | 9.1 essentials，Windows x64 | 探测流、检查时长、解码单声道 16 kHz、定位视频关键帧 |
| sherpa-onnx | 2.0.4，CPU | 由 Python 直接加载离线模型 |
| Silero VAD | 见 install.py 固定摘要 | 检测活动发言 |
| pyannote segmentation 3.0 int8、3D-Speaker CAM++ zh_en advanced | 见 install.py 固定摘要 | 分离说话时段，按文件临时聚类并按首次发言编号 |
| FunAudioLLM SenseVoice Small int8 | 2024-07-17 导出 | 中文、英文转写。试用 2025-09-09 的粤语微调版时普通话被标成粤语，现采用原版 |
| 图片识别 | 复用文档工具已部署的 PP-OCRv4 | 在原画面中返回左上角归一化区域，按实际播放时间定位 |

## 文件和协议

- 单件默认 32 MiB，WAV（8 位无符号或 16/24/32 位小端整数 PCM）、MP3、M4A（AAC）最长 60 分钟。MP4（H.264、可选 AAC）最长 10 分钟，单视频、至多一条音轨，最多双声道。解析工具限制长边 4096、总像素 3840 × 2160、平均帧率 60，至多 1000 个分片。超出支持条件时报告未覆盖。
- 业务层调用 `.local/media-venv/Scripts/python.exe -I apps/media-parser/run.py`，以 UTF-8 标准输入传入单行 JSON。输入仅含小写扩展名 `ext`、Base64 的 `data`、`part` 及空附件列表。工作目录应由业务层指定。工具使用私有临时副本，拒绝请求中的文件路径和网址作为输入。
- `part=probe` 检查真实时长、音视频轨道和解码内容，返回待调度的 `parts`、音频分片的 `part_seconds` 及探测问题。仅可使用同一文件版本清单中原样返回的分片名。音频以发言为单位，长句限制 25 秒。画面优先取首帧、场景变化帧和长镜头中的关键帧，不能覆盖所有瞬时画面。
- `units` 中的 `TRANSCRIPT` 和 `FRAME_TEXT` 均保留 `location.track`、原始播放时间 `[start_ms, end_ms)`。视频返回帧时间、旋转和框选位置，片段结束时间为下一关键帧或视频结束，不推断文字连续显示时长。音频使用匿名说话人和句段边界。语种差异、混合发言、过低音量、持续背景声和未知发言人进入复核。无声和无音轨分别标记，不生成语音。方言提示依赖识别模型的语种信号，无法覆盖全部方言。
- 仅在同一材料中使用匿名编号，不输出说话人特征。转写与候选字段均待核，金额和断言可跳回原音。任何重试都应由已授权的业务工作进程控制，不在工具内部重发请求。

## 合成验收

需要本机已安装 Windows SAPI 的 Huihui 和 David，字体为 Windows 微软雅黑。运行合成脚本只生成虚构对话，原始样本和模型不进入仓库。

```powershell
$env:PYTHONUTF8="1"
& .\apps\media-parser\make-voices.ps1
.local/media-venv/Scripts/python.exe apps/media-parser/fixtures.py .local/media-tools/fixtures
.local/media-venv/Scripts/python.exe -m pytest -p no:cacheprovider apps/media-parser -q
.local/media-venv/Scripts/python.exe apps/media-parser/measure.py
$env:PYTHONPATH="$PWD\apps\business-api;$PWD"
apps/business-api/.venv/Scripts/python.exe -m pytest -p no:cacheprovider tests/test_parsing_media.py --live -q -rs
```

2026-12-21 独立测试 15 项通过，用时 184.38 秒。首次跑测把首尾相连的半开区间判为重叠，检查原音时轴后修正测试断言，完整重跑通过。离线测试禁止测试进程的 Python 网络连接，FFmpeg 输入限本机文件，未关闭整机网络。

- 4.52 秒普通话的 WAV、MP3、M4A 三种编码均检出金额 20 万元。单用 VAD 时首句从 768 ms 开始导致遗漏开头，融合说话人时段后从 0 ms 定位。原话和规范金额 200000 都可核对。其他样本覆盖损坏、纯噪声、静音和 36.16 秒重复长段。
- 18.905 秒合成对话四个时段依次为 954–5701、5701–9793、9793–14678、14678–18905 ms，匿名标签为 1、2、1、2。对第二段注入超时后只恢复该段，第一段保留。另测交叠区间边界算法，未验证真实多人同时说话的准确率。
- 同机单进程测量包含探测和四段识别。探测 9.841 秒，全程 36.83 秒，Python 进程 CPU 时间 27.578 秒、工作集峰值 371.22 MiB。内存和 CPU 未累加外部解码进程。配置按每次推理两线程，仅供容量估计。
- 6 秒合成视频在 0、3000 ms 两个场景分别读出“还款金额200000元”和“借款日期2025年3月”，实际原画面归一化框均有效。有声、无音轨、含静音轨分别验证，工具缺失只影响对应画面。
- [评分说明](../../tests/reports/parsing-evaluation.md)单列完整质量目标。上述编码副本、故障注入与合成重复片段均不作为独立试点材料。

## 业务接入验证

在专用测试数据库和对象存储前缀上，使用 [test_parsing_media.py](../../tests/test_parsing_media.py) 的两个 `--live` 用例分别验证。沿用收件测试的 `receive`，只替代 Windows Defender 的扫描决定。FFprobe、FFmpeg、上传、对象存储、来源核对、主办受理、分片执行、结果入库、按当前权限查询及费用台账均走真实路径。此组不计入系统防护、真实案件质量或浏览器回放验收。

| 收件 | 探测 | 语音段 | 关键帧文字 | 检查结果 |
|---|---:|---:|---:|---|
| turns.wav | 1 | 4 | 0 | 说话人按首次发言编号，四段互不重叠且可定位 |
| speech.mp4 | 1 | 1 | 2 | 音轨 1 与画面轨 0 分开，金额与日期均有出处 |
| silent.mp4 | 1 | 0 | 2 | 无音轨，未生成语音 |
| silence.wav | 1 | 0 | 0 | 无声提示，无文字 |

- 正常组 249.70 秒。4/4 收件处理完成，13/13 探测和分片持久化，5/5 发言有时间定位、4/4 帧文字有时间和原画面区域。非本地调用数和外部费用均为零。
- 故障组 104.63 秒。复用有声视频作为故障样本，不重复计入正常组。4.52 秒音频按向上取整的 5 秒配置 67 秒时限。对音频分片注入超时，首次尝试和两次自动重试后进入部分完成。主办明确选择失败片段再试，原 2 个画面单元 ID 不变，音频成功，新增 1 个语音单元。实际复跑只执行该段。
- 既有网关离线检验 7 项通过。覆盖已有 ASR 任务号只查询、上传后恢复、未知用量和结算中断不重发及重试上限。对供应商使用本地测试替身，本次未向供应商提交任何音视频。

```powershell
$env:PYTHONPATH="$PWD\apps\model-gateway"
apps/model-gateway/.venv/Scripts/python.exe -m pytest -p no:cacheprovider -q apps/model-gateway/tests/test_cloud_policy.py::test_existing_asr_task_only_queried apps/model-gateway/tests/test_cloud_probe.py::test_asr_private_upload_checkpoint_then_resume apps/model-gateway/tests/test_cloud_probe.py::test_unknown_usage_and_failed_receipt apps/model-gateway/tests/test_cloud_policy.py::test_initial_retries_backup_and_no_loop
```
