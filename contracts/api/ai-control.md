# V0.5 内部调度契约 v1

[工作台 API](ai.md) 只提供受权查询、取消和恢复。[计量](ai-billing.md) 按物理调用归集。本文描述独立合成域的主机控制接口。浏览器、桌面登录会话、Celery 容器均无权调用。该接口无模型实测、材料上传、任意输入或密钥传输入口。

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
