# 案轴 V0.3 收件接口

[路由清单](intake.json) 使用 /api/v1 下的相对路径。C 代表 /cases/{case_id}，B 代表 C/submissions/{batch_id}，I 代表 B/items/{item_id}。同源会话和 X-CSRF-Token 延用现有接口。除 PUT 分片以外写请求需 UUID Idempotency-Key，已有对象修改带 If-Match 的双引号版本。按资格重查后同键同内容重放原回执，异参 409。401 清空重登，403 停止操作，404 对象不可见，412 回查后人工确认，422 校验或额度错误，503 恢复后先回查。

JSON 正文示例 `{"request_id":"00000000-0000-4000-8000-000000000001","data":{"state":"submitted"}}`。202 仅表示已受理，原件 GET 成功为带 X-File-SHA256 和 X-Request-ID 的二进制只读响应。PUT 使用 application/octet-stream、Content-Length 和 X-Part-SHA256，返回片号及摘要。检查失败或待核时没有字节返回。

GET /case-options 增量返回 evidence_intake=true 表示服务已支持收件。连接旧服务时客户端沿用 V0.2 按案上传授权格式，提示升级后再收件。

### V0.5 材料解析

启用后，按本案 intake-options 的 formats 和 format_details 展示扩展格式、可检查状态和未就绪说明。没有新增字段时沿用 PDF、PNG、JPG、JPEG。单件、批次上限和分片大小一律读取 limits。建批时逐件校验文件名、大小和总额。上传后先经本机防护扫描，按字节核对 UTF-8 文本、微信 JSON、Office 文档结构、音视频容器、编码及时间。加密、伪装及主动内容隔离，损坏件单独报告。检查依赖暂不可用时保留待检。其他合格件仍可核对。

主办核对后可在[材料解析](parsing.md)预览并选择仅本地处理。自动结果不能覆盖原件。重新核对来源时旧申请失效，须按新版本重新发起。合成混合批次见[真实扫描报告](../../tests/reports/parsing-scan.md)。

### 补证
GET C/intake-options 返回 actions、people、limits 和 tasks。主办 POST C/intake-tasks，正文 `{"owner_id":"本案 people.owner_id","title":"补交合成回单"}`，201 返回 id 和 open。GET C/intake-tasks 仅列当前可见任务。接收人使用 people.receiver_id。

### 权限矩阵
主办可派发、核对、读原件和整理，续传仅限本人。其他成员的 upload、read_original、organize 独立，分别按 case、task 或 item 及 levels 过滤。旧按案授权限 L1、L2。失效或移除隔离在途数据，交接暂停，接任主办逐项确认后原上传者须换发会话。已提交记录保留。

### A.11.3 按顺序重放

1. POST C/submissions 的单件示例为 `{"items":[{"item_key":"00000000-0000-4000-8000-000000000002","original_name":"01.pdf","size_bytes":2496,"sha256":"替换为实际64位小写摘要","provider_name":"模拟甲","source_type":"当事人","delivery_channel":"当面","receiver_id":"接收人UUID","received_at":"2026-09-03T10:15:00+08:00","copy_kind":"副本","sensitivity":"L2"}]}`。可带 task_id 或 prior_submission_id，更正逐件填 prior_item_id、change_reason。201 返回 id、submission_no、revision、items 中的 item_key 与 item_id。缺少提供人或机构时必须填 unknown_reason。
2. POST I/upload-sessions，201 取得 session_id、part_size、expires_at、received_parts。按从 1 起始的片号 PUT I/upload-sessions/{session_id}/parts/1。重复内容仍返回 200，替换已收内容返回 PART_CONFLICT。中断后重新登录、核对原清单并以新键换发，只传缺片。
3. POST I/merge，带条目版本和 `{"session_id":"当前会话UUID","part_count":1,"sha256":"整件摘要"}`。200 MERGED。缺片回查，HASH_MISMATCH 重新选件。全部合并后 POST B/submit，带批次版本，202 返回 batch_id、submission_no、state=submitted。响应丢失先 GET B，比对 receipt_no 和 request_id，若还未提交，按原键重试。独立新交付须新建批次。
4. GET C/submissions?state=submitted&limit=20，可选 task_id，后页追加 URL 编码的 cursor=next_cursor。GET B 按资格逐件返回 UPLOADING、MERGED、SECURITY_CHECK、ACCEPTED、FAILED、QUARANTINED、ISOLATED 或 BLOCKED。待检时仅轮询 GET。遇 UPLOAD_REVOKED 停止上传，STATE_CONFLICT 重新查任务和批次。
5. GET I/original?file_version_id=指定版本，200 返回 application/octet-stream。POST I/source-check 使用 `{"decision":"PENDING","reason":"待核来源","file_version_id":"版本UUID"}`，可选 CHECKED、RETURN。PATCH I/organization 使用 `{"category":"往来凭证","notes":"合成样本"}`。POST I/report-misfile 使用 `{"reason":"模拟错案"}`。三项写入使用最新条目版本。

### 故障及错案
误传立即封锁，主办从补证与核查任务查看原因。已下载副本无法远程收回，正确案件重新建批。缺少离线检查、待检存储读失败时保持 SECURITY_CHECK，无需重复交付。检查恢复后自动重试。过期临时片和无在用引用的过期候选由本机服务回收，原件和风险隔离样本不自动删除。
