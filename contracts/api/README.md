# 案轴业务接口

[V0.5 材料解析、定位及复核](parsing.md) · [路由清单](parsing.json)

[V0.5 任务进度、控制及用量权限](ai.md) · [六条常规路由样例](ai.json) · [内部控制消息](ai-control.md) · [成本字段映射](ai-billing.md)

[V0.3 收件、传输与逐件核对](intake.md) · [收件路由](intake.json)

[案件管理接口和复核流程](case-management.md) · [建案、成员、交接及操作记录样例](management.json)

## 基础认证接口

所有路径前加 /api/v1。使用同源 HTTPS 和 UTF-8 JSON。UUID 标识，RFC 3339 带时区时间。成功 HTTP 200，结构见 [四个认证接口逐项样例](auth.json)。body 为 null 时不发送正文。返回 Cache-Control 为 no-store。失败示例如下。

~~~json
{"request_id":"00000000-0000-4000-8000-000000000001","error":{"code":"AUTH_REQUIRED","message":"请重新验证身份。","retryable":false}}
~~~

1. GET /auth/bootstrap 建立短期浏览器上下文，取 csrf_token。Cookie 名 caseaxis_sid，HttpOnly、Secure、SameSite=Lax，Path=/api/v1。
2. POST /auth/login 携带本页 X-CSRF-Token，提交 login_key 和 password。密码核验成功直接建立本人会话，返回 account_id、membership_id、role、expires_at、csrf_token。
3. 成功登录轮换 Cookie 和 csrf_token。GET /auth/session 核对身份并恢复页面内存中的令牌，expires_at 是当前较早的到期点。只在主动打开或筛选案件时带 X-CaseAxis-Activity: user，轮询、刷新和重试不带。
4. POST /auth/logout 只带当前 X-CSRF-Token，删除当前设备会话及 Cookie。任何 POST 超时先 GET 会话，不自动重发。

| HTTP | code | 处理 |
|---|---|---|
| 400 | INVALID_INPUT | 修正参数或重新开始分页 |
| 401 | AUTH_REQUIRED | 清除受限内容，重新验证身份 |
| 403 | FORBIDDEN | 防伪校验失败，刷新确认身份 |
| 404 | NOT_FOUND | 资源不可见或不存在 |
| 409 | DEVICE_LIMIT | 已有三台设备在线，先退出一台 |
| 429 | LOGIN_LIMITED | 连续失败五次，十五分钟后再试 |
| 503 | SERVICE_UNAVAILABLE | 恢复后先检查会话，仅此错误 retryable 为 true |

登录错误不区分用户、密码和启用状态。临时身份只能用于一次成功登录。审计仅保留请求号和脱敏事件。

## 案件查询接口

[示例包含空集合、完整概览及两种故障](cases.json)。GET /cases 接收可选的 status、case_type、q（案名或案号子串）、limit（默认 20，1 到 100）及 cursor。返回当前可见范围内的 total、items 和 next_cursor。末页游标为 null，切换身份或条件须丢弃游标。每条记录与详情字段相同。

GET /cases/{case_id} 接收 UUID，返回内部案号、标题、类型、阶段、状态、主办标识及姓名、权限、可用动作、案由、代理方、客户目标、创建时间、案件角色以及 revision。未知值为 null。两项接口均须持有本人会话，禁止写操作。
