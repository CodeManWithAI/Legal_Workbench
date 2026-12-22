# 本案检索 · v13

在 /api/v1/cases/{case_id}/organization/retrieval 下使用原会话。POST 带 CSRF，构建另带 Idempotency-Key。默认 v11/v12 不启动索引，未启用返回不可用。服务端按当前律所、成员、逐件 read_original、来源及版本过滤。审核区另要求原解析审核区资格。无案件资格返回 404，仅上传返回 403，不返回被过滤内容或数量。

| 方法和路径 | 输入及结果 |
|---|---|
| GET /status | 本人范围可见的进度、已就绪、失败、跳过原因及能否补建 |
| POST /build | 空对象，办理中主办按案补建，重复请求合并。只处理已有内容，不启动解析 |
| POST /search | q 必填，filters 可选 person、event、min、max、from、to。金额按元，日期为原文明确记载的日期。返回证据包标识、三路状态、覆盖缺口和排名 |
| POST /review | 同上，仅限审核区，返回临时待核线索，不生成正式证据包 |
| GET /packs/{id} | 本人证据包，沿用当时引用和排序，标记已失效版本，不返回无权记录 |
| GET /source/{id} 或 /review-source/{id} | 以内容版本 ID 重新核权并登记，再返回收件、文件版本、原文及定位。旧正式引用带 pack 参数 |

每路先限制有效集合再计算，未执行、失败、无命中分别显示。查询、原文与向量禁止写入审计或发往外部。

筛选值为字符串，金额用十进制元，日期使用 YYYY-MM-DD，两端均包含。例 `{"q":"借款交付","filters":{"min":"450000","from":"2025-01-01"}}`。关键词、结构化和向量检索使用同一筛选范围，金额写在 q 中仅参与排序。当前整包返回，不接收旧游标。

状态默认只返回正式层。审核区使用 `status?layer=review`。counts 按件，eligible 和 ready 按片段，version 是可见集合的摘要。搜索结果含 rows、paths、rerank、eligible、unindexed、elapsed_ms、version。rows 保留版本 ID、收件、文件版本、位置、各路 ranks、融合次序 fusion、最终 rank 和 reverse 待核提示。正式结果另有 pack。回放时 history 为真表示当时原文已退出当前集合。原件二进制仍由原收件接口逐次核权。

鉴权失败或集合在计算期间变化时丢弃结果。状态 409 要求重新查询，503 表示无法安全完成请求。证据包只保留引用和排名等必要元数据。查询请求不进入地址栏，前端不持久化查询条件和片段。
