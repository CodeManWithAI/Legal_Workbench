# V0.5 材料解析接口

路由清单见 [parsing.json](parsing.json)。前缀为 `/api/v1/cases/{case_id}/parsing`。同源会话、请求编号、CSRF、Idempotency-Key、If-Match 及 no-store 沿用收件接口。例中的尖括号需替换为本次读取的值。

## 收件与受理

通过 `GET /case-options` 的 document_parsing 和本案 `GET /intake-options` 的 formats、format_details、parsing_enabled 判断可用范围。旧服务仍使用 PDF、PNG 和 JPEG。扩展格式包括 DOCX、DOC、XLSX、UTF-8 TXT、微信交换 JSON、WAV、MP3、M4A 和 MP4。单件默认 32 MiB，每批最多 10 件、96 MiB。核对来源仍使用原 source-check 操作。「仅核对」至此结束。「核对并解析」核对成功后读取 options，进入预览，用户明确开始才调用受理接口。退出预览不产生任务。旧件可在材料库多选。

`GET /options` 返回可见收件及精确版本、动作和历史。仅在任主办能启动、查看费用和控制任务。受理请求 `POST /batches` 的示例正文如下。

```json
{
  "items": [{
    "item_id": "<item_id>",
    "file_version_id": "<file_version_id>",
    "revision": 2,
    "source_revision": 1
  }],
  "local_only": true
}
```

受理上限 100 件，成功返回 202、批号 id 及 runs 中的 id、item_id、revision。相同请求键重放前重新核权。混入越权、陈旧、重复或未核对项整批拒绝。已完成的版本从原运行明确选择重新解析。旧请求保持本地。纯本地费用为 0 元，已登记外部派发但无结算回执时实际费用返回 null。接口不接收模型、URL、原文、样本名或任意路径。

## 执行与回放

`GET /runs/{id}` 返回状态、进度、失败范围、原文单元、候选、位置、初核、决定和关联建议。主办可从原案件的 `/ai-runs/{run_id}/events` 订阅进度。页面刷新只回查。主办读取批次详情时，estimated_cost 和 actual_cost 为整批外部费用。其他成员不返回费用字段。批次详情要求全部材料可见。只获部分授权时可用批次健康报告查看自己有权复核的范围，不含其他材料的数量和重复提示。批次与案件健康报告使用 `GET /health?batch_id={id}` 和 `GET /health`。探测单元也记录执行进度，具体页数以位置和用量为准。

运行摘要的 can_retry、can_cancel、can_resume、can_reparse 分别标明当前身份能否使用对应操作。历史版本只读。后任主办可以重新解析，不能重试前任的失败片段。重解析的 reprocess_scope 为 full，表示整件重算。取消新版不会重新启用旧版的待核关联。

控制操作使用最近的运行 revision 作为 If-Match（双引号包裹）。retry 可传 `{"parts":["53"]}` 指定失败片段，空列表选择全部失败片段。cancel 停止后续处理。resume 仅恢复可恢复的暂停。reparse 创建新运行，保留前版。到期或被撤权的旧任务无法靠重试重新授权。对每个运行读取时，复查当前身份、案件及收件状态。

`GET /items/{id}/media?file_version_id={version}` 接受单个字节范围，返回 206 和 Content-Range，整件为 200，无效范围为 416。按准确存储版本校验原件摘要。禁止缓存。文件分段读取的每次请求均独立核权。录音和视频以毫秒记录起止时间，原生页框坐标按左上角归一化。结构化材料通过段落、表格坐标、工作表单元格、字符范围或消息标识定位。

## 排查与恢复

- 页面断开时重新登录查看原批次、运行和进度。已返回批号的请求无须重新建批。运行中的分片由租约回收，超时最多自动重试两次。第 53 页单独失败时，只重试该页。
- 如提示工具暂不可用，检查对应独立环境、网关文件和脚本。按[文档](../../apps/document-parser/README.md)或[音视频](../../apps/media-parser/README.md)说明核对 LibreOffice、FFmpeg、识别权重。修复后由原主办恢复，恢复请求传空对象。已成功的片段保留，已失败的范围另行重试。
- 交接、过期、错案封锁或来源变更会阻止旧授权继续执行。交接后由接任主办重新发起。来源变化先重新核对。封锁件不得继续处理。已经开始的本地调用保留计量。离线组件或来源仍不满足条件时，查看健康报告和未覆盖位置，必要时人工核录。
- 新版本完整重读所选原件。旧版的单位、补录、引用和决定留存。重新解析前后的差异按原文位置核对，不自动用新版替换已纳入材料。

## 复核

操作使用最近的 review.revision。claim、release 的正文为空对象。领取后以 suggestions 提交 `{"text":"校对后的原文","reason":"对照原件"}`，提交后释放。独立授权律师使用 decisions，decision 为 ACCEPT、RETURN、SUPPLEMENT 或 REJECT，reason 必填。补录与采纳均保留原始版本。正式纳入、拆分、来源与事实继续走既有整理接口，采纳不自动纳入。

例如某金额问题已由助理提交建议，律师用最新版本号调用 `POST /reviews/{id}/decisions`。每条请求独立使用新幂等键。

```json
{"decision":"ACCEPT","text":"实收450000元","reason":"对照第2页收款栏原文"}
```

缺少内容时可用 `{"decision":"SUPPLEMENT","reason":"缺少凭证第二页"}` 标记待补。对应原件位置明确后，以 ACCEPT 和经人工核对的文本完成补录。缺乏有效定位的问题不能直接生成内容。复核区保留原始自动结果和操作历史。退回用 RETURN，拒绝用 REJECT。采纳、拒绝后不可重复改写该决定。

关联候选按两端原文版本生成。身份需要 verify_fact，材料来源和信息来源分别需要 confirm_origin 及两端当前查看权。以候选 revision 提交 `{"decision":"CONFIRMED","reason":"核对两件原始凭据"}` 或 REJECTED。初始 revision 为 0。决定不会将其他关系设为已核实。

无身份 401，已知越权 403，不可见对象 404，状态或重复请求键冲突 409，陈旧版本 412，非法引用 422，依赖故障 503。受理和决定只在业务数据库写入。独立解析进程使用标准输入接收单一版本，返回有界 JSON。无数据库、桶凭据或云端调用密钥。队列仅存标识、分片与摘要。

## v22 解析选择

`GET /options` 逐件返回允许的 provider（mineru 或 omni）或 local_reason。未配置、旧库、非主办、未授权、L2/L3 和未分级不提供外部选项。仅纯本地请求保持原协议。首次解析或重新解析选用外部服务时提交下面的组合，首次另附 items，重新解析沿用原版本及 If-Match。

```json
{"local_only":false,"confirmed":true,"mode":"hybrid","routes":{"<item_id>":"mineru"}}
```

mode 为 cloud、hybrid、manual。routes 只含本批允许外发的项目，其余保持本地，格式不匹配、越界、未确认一律拒绝。系统设置保存在当前浏览器的成员偏好中，后端根据实际请求冻结每件 profile。没有外部候选时展示原因。

允许外发的项目先本地检查敏感线索。PDF 按页渲染，图片与 Office 传文件内容，音视频传分段语音或关键帧。混合模式按本段空结果、异常、识别置信度低于 0.90 或音视频缺少置信度等信号决定是否增强。TXT 与微信交换 JSON 本地精确读取。Office 中原生段落和单元格作为定位依据，云端文字比对发现差异时送核。每个工作单元最多登记一次外部派发。外部失败不自动重发，核对记录后由主办重新解析并再次确认。usage 的 dispatches 是派发登记数，不等于供应商结算次数。
