# V0.4 整理接口

[已注册路由](organization.json) 均在 /api/v1 下，采用 V0.3 同源会话、CSRF、请求号和 no-store 约定。POST /search 是只读查询。其余写请求带 UUID Idempotency-Key，修改已有对象带 If-Match 双引号修订号。对象 id 始终定位精确版本，chain_id 标明历次版本所属的同一对象。详情另取历史与关联记录。变更成功只返回标识和修订号，页面重新读库。历史查看仍按当前授权。

例如在本案 organization 下 POST search，正文为 `{"view":"items","query":"回单","limit":20}`。结果包裹为 `{"request_id":"脱敏","data":{"items":[],"total":0,"next_cursor":null}}`。列表及计数先做权限过滤。无权案件 404，操作越权 403，过期 412，状态或幂等冲突 409，引用与定位错误 422，依赖失败 503。响应丢失时先回查，再用同一请求键和原内容重试。

检索视图为 `items`、`entries` 或 `issues`。关键字 `query` 最长 200 字符。可组合 `filters` 中的 batch、source、date、person、type、tag、quality、state，每项最长 120 字符。服务端先限定律所、案件、原件及可见版本，再由 PostgreSQL 参数化查询并按字面匹配，忽略英文大小写。每个目标只计一次。按时间降序，同一时间按修订号降序、ID 升序。每页 `limit` 默认为 20，允许 1 至 100。下一页沿用条件并传入 `cursor`。游标有效期 30 分钟，身份、条件或可见版本改变时从首页重查。`workspace` 用于加载工作台的已授权快照。

GET items/{id} 查询精确收件及匹配标注样例。POST items/{id}/units 按收件修订号提交 file_version_id、page、box（归一化左上角 x、y、宽、高）、quote、quality，source 可为 MANUAL 或 FIXTURE。GET units/{id} 取原文历史。POST items/{id}/reviews 带 file_version_id、unit_id、decision、reason 和可选 field、value，建议需草稿编辑资格，纳入等决定需材料核验资格。原件仍走收件只读接口。

POST drafts 传 groups 和 submit。每组含 title、category、tags 及有序 units 原文版本编号。GET drafts/{id} 查历史，POST 其 revisions 按当前修订号另存，POST decisions 带 decision、reason 和可调整的 groups。GET entries/{id} 回查，POST withdrawals 带 reason 撤销。GET refs/{id} 返回指定位置与原收件，不改绑到最新版本。

从正式条目、事实、来源和冲突回看原文均先调用 GET refs/{id}。当前权限核对通过后，在同一事务登记 `org_locate`。审计目标为引用 ID，详情包含 entry_version、revision、file_version、unit_version 和 grants，不保存摘录。成功后客户端核对原件与文件版本，按返回的 `part.page` 和 `part.box` 定位，`history` 标识历史引用。审计写入失败返回 503，界面不打开缓存位置。原件读取仍单独鉴权和审计。

POST propositions 用 question、ref、purpose、direction 登记一个命题和原话。主体 subject、说话者 speaker、event、from_at、to_at、recorded、precision 分列。时间采用带时区 ISO 8601。已有命题 POST uses 追加正反用途，附 prior 和 reason 后逐版核验。lawyer=true 需要事实核验权。POST facts 传 statement、uses、amount，明确人工或模拟来源。GET facts/{id} 含有效性、历史及关联。POST assessments 传 support、reason、gap。POST decisions 带当前在用版本 current、decision、statement、uses、scope 和 reason，提升为工作前提须有有效正向依据。

POST propositions/{id}/origins 输入 uses、dimension、origin_key（稳定来源引用）、path、relation、reason、缺失 missing。GET origins/{id} 返回组版本及独立计数。POST decisions 按组修订提交决定和 independent。POST propositions/{id}/issues 提交 uses、issue_type、risk、question，GET issues/{id} 回查，POST decisions 转入核查中、已有解释、仍存在争议或律师已处理，处理时必填理由和范围。

冲突由独立的 `manual_issue` 保存版本。详情的 `record.state` 表示当前展示状态，触发重新核查时 `prior_state` 为原决定。历史数组 `history[].state` 始终为各版原始状态。工作台列表在重新核查期间同时返回展示状态与原决定。
