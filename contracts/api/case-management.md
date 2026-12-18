# V0.2 案件接口

所有路径相对 `/api/v1`，沿用 [V0.1 认证和查询](README.md) 的 Cookie、同源 HTTPS 和响应封装。新增路由见 [方法和示例](management.json)。写入使用 `X-CSRF-Token` 与 UUID `Idempotency-Key`，修改时用带双引号的 `If-Match`。新建返回 201，更新返回 200。401 重新登录，403 无权或复核失败，404 不存在或不可见，409 区分 DEVICE_LIMIT、KEY_CONFLICT 和 STATE_CONFLICT，412 STALE_REVISION 要求刷新确认。

同一业务意图使用相同请求键和相同业务参数。超时先查当前状态，仍有权限时可用原键重试。服务端只重放已成功的最小回执，写入不会重复。同一请求键对应不同内容时停止重试，刷新后重新确认再用新键。失去访问权后仅收到 404。

成功样例 `{"request_id":"00000000-0000-4000-8000-000000000001","data":{"revision":2,"case_revision":2}}`。旧版本示例 `{"request_id":"00000000-0000-4000-8000-000000000002","error":{"code":"STALE_REVISION","message":"资料已更新，请刷新并核对后再提交。","retryable":false}}`。请求号用于排查，禁止保存复核密码、证明或会话凭据。

## 建案与编辑

通过 GET /case-options 获取建案资格、主办人选、类型和阶段。POST /cases 提交 title、case_type、stage、lead_id，选填 cause、represented_party、goal。成功返回 id、case_no、status、revision。指定另一位合格主办时，创建人未入组便无法读取该案。PATCH /cases/{case_id} 可修改除主办外的六项资料，选填字段传 null 清空，省略时不变。GET 列表、详情新增 created_at、goal 和 case_role。只有在任主办拥有 edit、manage、handover 动作。旧类型可以查询和保持不变，新类型从选项中选择。

## 团队与密码确认

用 GET /cases/{case_id}/candidates 选择 member 或 lead 人选。POST members 的 member_id 来自同所人选，与登录时的 membership_id 同类。返回的 id 才是成员行，作为 grantee_id 和移除对象。成员入组可查资料，上传授权另行配置。GET members、grants 支持 limit 和 cursor，列表含 items、total、next_cursor、case_revision。grants 可按 grantee_id 和 action 过滤，非主办只能读取自己的授权。

POST /auth/step-up 传 action（grant、revoke、remove、handover、confirm）、case_id、target_id、password 和 payload（即随后要提交的完整业务参数），携带相同的请求键及版本。目标在授权和交接时为案件，撤销和确认时为授权，连带撤权时为成员。成功获取 proof 和 expires_at，120 秒内用 X-Step-Up 单次提交，换参数或目标重新验证。密码错五次后暂停复核 15 分钟，登录时限与计数独立。

授予使用 action=upload、scope=case、valid_until（含时区），默认即刻生效。撤销和成员移除填写 reason。发权、移除按案件版本，撤销和确认按授权版本。授权结果含 id、revision、case_revision。过期自动不可用，重新入组不会继承旧授权。本版只配置权限。

## 交接和操作记录

POST handover 只接受 new_lead_id（同所合格律所成员）和 reason，按案件版本复核。成功返回 lead_id、revision 和 paused_grant_ids。未提交或取消不会改变案件。超时先核对当前权限，旧主办已不可见时由接任人确认结果，不能凭 404 推定交接成功。POST grants/{id}/confirm 传 valid_until，按暂停项版本逐条复核，不得延长原有效期。GET grants 的 can_confirm 只对当前主办、本次交接暂停且尚未到期的授权返回 true。早前交接遗留的暂停授权仍不可用，需先撤销再按需重新发放。201 返回新 id 及 prior_grant_id。

GET audit 以服务器会话过滤记录。概览取 limit=5，历史页用 next_cursor 翻页。主办查全案，其他成员只能查自己执行的记录。没有权限时不返回计数。示例中的 object_id 为案件成员或授权行 ID，不能用律所成员 ID 替代。
