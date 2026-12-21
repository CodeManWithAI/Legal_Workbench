# V0.5 内部调度契约 v1

[工作台 API](ai.md) 只提供受权查询、取消和恢复。[计量](ai-billing.md) 按物理调用归集。本文描述独立合成域的主机控制接口。浏览器、桌面登录会话、Celery 容器均无权调用。该接口无模型实测、材料上传、任意输入或密钥传输入口。

## 业务材料的本机通道

[材料解析](parsing.md) 使用本机进程管道。业务与合成域共用配额和租约机制。业务库用 PARSING 且 sample 为空区分业务任务，SAMPLE 必须有固定样本。下文 HTTP 控制入口、合成投递和自检凭据均不能领取、续期或结束业务分片。主机调度器仅在开启解析且已完成迁移时读取本域待发标识，不把材料送入合成消息队列。当前单个应用进程顺序消费，跨进程领取按本机容量限流，上限两个并发名额。

1. 主办按收件、文件和来源决定版本受理。运行、三个预算账户的零元预占、待发标识和审计在同一事务写入。工作输入保存版本摘要及依赖，投递按分片和代次去重，不含正文、凭据、下载地址。
2. 每次领取使用独立 UUID，租约 45 秒。开始和取件时校验当前主办、来源、文件、扫描状态及内容摘要。工作进程用对象名称及不可变存储版本取得单件字节。本地网关入口为 `apps/model-gateway/gateway/local_parsing.py`，只接收父进程的一次性标准输入。首行是 purpose、lease、source、level、part、ext、digest、expires、budget 和 local_only。第二行只含 ext、part、data 和 attachments。data 为单件 Base64，附件只传本案已核收件标识。每条调用均核验时限、范围、零元预算、固定工具和原件摘要。只允许本地处理，不导入付费适配器。输入内容不能修改执行策略。
3. 进程在 Windows 作业对象内运行，限制进程数 12、内存 3 GiB、处理器时间为执行时限的两倍。主机每 10 秒检查临时目录和租约，目录上限 512 MiB。Python 进程阻止网络连接，解析工具只允许本机输入。该机制不等同于操作系统网络隔离。退出回收进程树和临时目录。清理器只处理所属库中租约已结束且超过五分钟的遗留目录。
4. 本地分片按实际调用记次数，并按可用结果记录页、段和时长。心跳及结果仅接受当前代次。结束时重复检查主办、原件、来源、位置和结果。接受记录、审计、进度、用量、依赖和复核记录同事务生效。过期或重复回调不参与结算。工具缺失时暂停，保留已完成的范围。本版无启用云端业务调用的开关。

## 身份与请求

仅在回环地址监听。桌面检查端口默认 18183，独立联调为 18184。每次 POST 到 `/control/{action}`，请求体为 JSON 对象，带 `X-Version: 1`、`X-Service`、`X-Time`（Unix 秒）、`X-Request`（新 UUID）和与服务身份匹配的 Bearer 凭据。授权失败返回 403。时间偏差超过 30 秒、当前控制进程内 65 秒内复用请求号、版本不符、未允许的动作、缺字段及额外字段返回 400。损坏 JSON 可返回 422。进程重启后的执行幂等性由数据库的事件号、代次、租约和调用号保证。

| 身份 | 动作 | 请求字段 | 响应和约束 |
|---|---|---|---|
| SERVICE | outgoing | 空对象 | 返回待发票据数组，最多 32 项 |
| SERVICE | confirm | event | 发布确认，重复更新无效 |
| SERVICE | delivered | event、pool | 事件代次与池名匹配后生效一次，返回布尔值 |
| SERVICE | claim | 空对象 | 有可执行工作时返回租约 UUID，无槽位返回 null |
| SERVICE | recover | 空对象 | 每次回收最多 32 份过期租约，返回数量 |
| GATEWAY | ready | lease | 识别 local 或 simulation，本地权重校验和预热期间继续续租，尚无模型调用 |
| GATEWAY | begin 或 local | lease，local 还需 version | 再次核权和检查额度，返回 call、model、capability、mode，拒绝返回 null。local 绑定权重、库版本、池化、维度和精度，缺件报 missing 并暂停。专用联调库额外给固定的 delay_ms 用于测量并发 |
| GATEWAY | heartbeat | lease | 仅当前有效代次可以续租，返回布尔值 |
| GATEWAY | finish | lease、report | 当前代次首次生效返回 true，旧结果返回 false，已发用量可补记一次 |
| 两者 | ping | 空对象 | 近 12 秒内通过鉴权的角色名 |

## 消息与回执

业务消息使用 JSON、持久投递、发布确认和手动消费确认。五个业务池为 `parse:ocr`、`parse:asr`、`extract:llm`、`mining:agent` 和 `research:rag`。下例的事件号仅用于展示格式。

```json
{"v":1,"event":"55de05c4-e4e2-44bf-b62b-1ffed930f397","pool":"parse:ocr"}
```

Worker 验证票据与本池一致，转交到 `ai.claim`。主机收到后向控制接口确认，申请租约并把 `{"v":1,"lease":"0cb6577e-c14b-47d1-a2a6-551a2a36acbe"}` 放至 `ai.gateway`。推理期间由主机网关每 8 秒续租一次，租约有效 45 秒。消息只带控制标识。合成内容固定在网关内，不从消息还原正文。

```json
{"lease":"0cb6577e-c14b-47d1-a2a6-551a2a36acbe","report":{"call":"af174a8d-ace7-4770-b1ba-37aba7d0e57b","model":"qwen-vl-ocr","usage":{"pages":1,"calls":1,"input_tokens":48,"output_tokens":5},"elapsed_ms":200,"reason":null}}
```

调用号和模型须匹配已登记许可。成功必须有受支持的数值用量，失败分类限定为 QUALITY、UNAVAILABLE、TIMEOUT、CONFIG。状态和用量在同一事务提交。过旧回执不更新结果指针。主机控制接口只允许本地与模拟模式，付费合成探测走[独立批次](../../apps/model-gateway/CLOUD.md)。
