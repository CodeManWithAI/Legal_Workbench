# V0.5 文档解析验收场景与证据

2026-12-21 对照 PRD V3.9 附录的九个 AT 场景和 [OpenSpec 设计第 6 节](../../openspec/changes/document-parsing/design.md)，按本版实际处理的步骤核对。下表区分本次单独复跑、已有实测记录和用例中的断言。只列出断言的部分不单独宣称本轮通过，跳过不计成功。材料均为合成数据。

## 本次复跑记录

| 范围 | 结果 | 说明 |
| --- | --- | --- |
| [test_pdf_split](../test_parsing_split.py) 的 `lead`、`counsel` 两种身份 | 2 项通过，52.58 秒 | 两次独立案件使用同一种四页 PDF，分别检查 AT-11 与 AT-42。独立本地解析器读取实际文件，收件辅助函数仅替代 Windows Defender 的返回值，未替代候选、权限、存储、审计或下载。 |
| [test_restart_before_commit](../test_parsing_restart.py) | 1 项通过，99.37 秒 | 真实扫描后中断测试专属工作进程。等待 45 秒租约自然到期，新进程重新取件，拒绝旧结果。两页仅各有一份有效结果，4 次本地调用，2 页用量，0 元。 |
| [跨案、跨所、交接与迟到回调](parsing-restart.md) | 4 项通过，51.15 秒 | 具体断言见文末。独立测试库未影响共享容器，未执行共享环境停机。 |

## 九项场景

### AT-09 混合材料与位置

- [test_document_round_trip](../test_parsing_documents.py) 同批核对原生 PDF 第 1、2 页、微信截图消息、JSON 消息编号和 XLSX 流水行 `A2:I2`，保留账号前导零。[test_office_chat_and_pdf](../test_parsing_ui.py) 核对浏览器中的页框、表格原行、消息上下文和换号后的不可见性。
- 文档组件的 [test_pdf_scan_native_dedup](../../apps/document-parser/tests/test_ocr.py) 将图片嵌入原生页，检查扫描文字区域及重复文字层冲突。[test_bank_pdf、test_bank_image](../../apps/document-parser/tests/test_banks.py) 分别核对 PDF 和图片流水。[文档组件记录](../../apps/document-parser/README.md) 记载合成图片经定位再读后覆盖 45 个表格位置，4 行交易各有 9 个字段。
- 扫描页与批量收件分别验证。两份冻结评测材料仅为 TXT 和 JSON，未覆盖混合卷宗的全文准确率与定位准确率。

### AT-10 手写、身份与缺失时间

- [test_pen_entry_review](../../apps/document-parser/tests/test_ocr.py) 以合成蓝色笔画触发手写复核和二次识读。[test_five_dimensions](../test_parsing_controls.py) 注入低清、置信度低、两次读数矛盾和缺字等结果，检查质量告警。
- [test_independent_identification](../test_parsing_permissions.py) 以借条 50 万、回单 45 万及否认收款的聊天检查同名候选、确认和驳回，事实表保持空白。[test_case_chat_schema、test_classification](../../apps/document-parser/tests/test_core.py) 区分缺失时间告警、记录日期和事件日期。
- 合成笔画只检查复核分流。未测真实低清手写金额准确率。单独出现缺时告警不能证明所有缺失日期均未被其他时间填充。

### AT-11 自动拆分建议与权限

- [`test_pdf_split[lead]`](../test_parsing_split.py) 的本地规则在第 1、2、4 页识别“借款合同”“转账回单”“催告函”三个 `SPLIT` 起点。用例按原页顺序把起点转为三组。主办核定、纳入后，助理将第 3 页送达地址从回单末尾移至催告函之前，提交修订。助理确认返回 403，拒绝审计与请求标识一致，正式条目仍为 0。
- 主办确认后生成 3 件，分别覆盖第 1 页、第 2 页、第 3 至 4 页。逐件核对单元、页码、位置和原件摘要。助理试图改金额并确认关键事实被拒绝，事实记录未变。撤销最后一件后保留 2 件，历史引用可查，下载字节及 SHA-256 与上传一致。
- [test_assistant_draft_lawyer_split_and_withdraw](../test_parsing_ui.py) 检查助理页面无确认按钮和主办操作，使用三段 TXT。PDF 测试通过业务接口完成，未检验浏览器自动填充 PDF 分组或模型拆分准确率。

### AT-26 录音、视频与 Word

- [test_real_media_pipeline](../test_parsing_media.py) 对应[媒体实测](../../apps/media-parser/README.md)的 4 份收件、13 个探测及分片、5 个带时间的发言和 4 个带时间及区域的帧文字。两人合成对话分为 4 段，无音轨视频不生成语音。[test_media_jump](../test_parsing_ui.py) 从文字跳转至原音和视频，[test_range](../test_parsing_recovery.py) 检查范围读取。
- [test_document_round_trip、test_doc_round_trip](../test_parsing_documents.py) 及 [test_word](../../apps/document-parser/tests/test_core.py) 检查标题、段落和表格位置。旧 DOC 经过转换，不能可靠映射表格时保留段落及转换提示，不补造原页。多人合成样本没有独立标注的匿名归属时长分母。

### AT-37 金额更正与复核

- [test_replayed_amount_correction](../test_parsing_impacts.py) 将同一 TXT 单元按整句与金额区间引用两次，将 500000 元更正为 450000 元。重复提交得到同一回执，过期版本返回 412。事实只产生一次对应复核，保留两处引用和旧原文，旁边签收条款没有受影响。新金额重新纳入后可查，撤权后查询及回查均被拒绝。
- 这里的两个逻辑范围是同一内容单元的两处引用，未生成真实聊天检索窗口。按设计，检索窗口重建与索引耗时留至 V0.6。

### AT-42 协办暂缓、失权、过期及撤销

- [`test_pdf_split[counsel]`](../test_parsing_split.py) 使用独立协办会话。协办选择暂不拆分，助理重新提交。收回确认权后尝试确认当前草稿返回 403。重新授权后确认被新版本替代的旧稿返回 412。每一步均核对正式条目数为 0，两次拒绝均以请求标识匹配 `org_decide` 的拒绝审计。
- 当前有效稿获确认后逐件核对 3 件的范围和引用。协办撤销最后一件，当前正式条目为 2 件。原第 3、4 页两处引用保留历史标识，前两页仍有效。核对两次成功决定、一次撤销审计及原件下载哈希。过期指草稿版本已失效，未模拟墙钟超时。
- [test_split](../test_org_drafts.py) 另检查相同请求重放、撤销后的重新归并和审计中断拒绝回查，使用人工单元及注入的审计异常。

### AT-54 OCR 与 ASR 分片超时

- [test_page_53](../test_parsing_recovery.py) 真实接收百页 PDF，注入探测结果、逐页输出和第 53 页超时。检查每页时限配置 90 秒、首次加两次自动重试、其余 99 页保留。人工重试后仅该页多次执行，共 104 次尝试，成功页用量为 100。
- [test_retry_only_failed_speech](../test_parsing_media.py) 在真实视频处理链中替代音轨前三次调用，返回超时。[媒体实测](../../apps/media-parser/README.md) 记录按 5 秒配置 67 秒时限，人工重试只重跑音轨，两个画面单元标识不变。没有实际等待每次 OCR 或 ASR 时限耗尽，也没有调用付费服务。

### AT-89 微信多来源与缺附件

- [test_continuous_wechat_chat](../test_parsing_documents.py) 已实跑通过，39.51 秒。两张合成 PNG 倒序收件，5 个气泡含 1 条重叠。另有 5 条乱序同源 JSON 消息和一个同案 TXT 附件。实际运行本机 OCR，得到截图与导出间 4 组重叠及截图间 1 组重叠，核对方向、位置、消息顺序和原附件。仅出现“语音”文字且无附件时没有生成转写。此用例只替代收件防护决定，未测纯图标气泡。

- [test_long_chat、test_chat_overlap_order_and_gap、test_missing_and_recall](../../apps/document-parser/tests/test_ocr.py) 分别核对长图方向与位置、跨图重叠顺序及断档、撤回和语音气泡提示。长图经过本地 OCR，跨图衔接和空语音气泡另用构造的单元验证，保留重叠原文。
- [test_case_chat_schema](../../apps/document-parser/tests/test_core.py) 按可用附件清单核验消息引用、版本和编号。[test_chat_cross_case](../test_parsing_permissions.py) 已复跑，外案附件只提示问题，响应未暴露其标识。[test_office_chat_and_pdf](../test_parsing_ui.py) 核对 JSON 上下文和缺附件提示。未见同一会话多张实图、导出及独立媒体附件在一次浏览器会话中的完整串联证据。

### AT-90 不支持的导出、补录与重解析

- [test_case_chat_schema](../../apps/document-parser/tests/test_core.py) 对不支持版本不生成单元。[test_health_and_supplement](../test_parsing_ui.py) 检查未知版本显示未完成范围和重试入口，同时对 PDF 页码问题执行退回、待补及人工补录。
- [test_partial_transcript_supplement_reparse](../test_parsing_impacts.py) 使用合成 WAV，注入两段转写及第二段故障。缺少补录正文时采纳请求已返回 422，问题保持开放且无审核历史。补齐后核对失败时段、人工来源 `SUPPLEMENT`、审核历史、新旧文本、原件及原引用。原运行仍为部分完成，自动文本量保持 1 条，人工补录不增加自动成功数。[test_no_credit_for_manual_or_unmeasured](../test_parsing_eval.py) 检查评分排除人工和未测结果。
- [test_compare_audio_supplement](../test_parsing_compare_ui.py) 在多人合成 WAV 的一段注入超时，保留其余真实解析。浏览器检查重解析后显示同段旧补录、作者和时间，邻段不显示该补录。缺项检查限于上述失败段，未覆盖所有材料类型。

[批次和历史权限](../test_parsing_authority.py) 补充 3 项实测，24.22 秒。仅授权一件时健康报告不包含隐藏件或对应的重复提示。取消重解析后旧关联不能核定。历史运行和前任主办的失败项不能重试。接任主办仍可另行发起新版本。

## 共同边界与复现

[中断报告](parsing-restart.md) 已记录 `test_switch_and_transfer` 的跨律所 404 与交接阻断、`test_chat_cross_case` 的外案附件隔离、`test_late` 的来源退回和 `test_snapshot` 的模拟租约过期。真实中断只停止专用解析工作进程。另见[文件准入扫描](parsing-scan.md)、[迁移与回退](parsing-continuity.md)、[评分分母与未测项](parsing-evaluation.md)。本次不据工程演示判定 50 份试点或 700 份完整集达标。

在仓库根目录运行以下命令复测两个 PDF 分支。收件、工作队列、私有存储和本地解析器需可用。其它场景的代码入口见各节，浏览器用例及真实组件需单独准备对应环境。

```powershell
$env:PYTHONPATH = "$PWD\apps\business-api;$PWD"
$env:PYTHONUTF8 = '1'
& .\apps\business-api\.venv\Scripts\python.exe -m pytest -q -s -p no:cacheprovider --tb=short --live tests/test_parsing_split.py
```
