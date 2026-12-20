# 案轴 V0.5 费用明细与汇总

## 查询范围

`GET /api/v1/cases/{case_id}/ai-usage` 继承[案件任务接口](ai.md)的身份和独立费用权限校验。只有隔离库中仍在办理且有有效任务的案件可查。当前主办律师仅可查询本律所、本案、本次成员任期内由本人发起的有效任务。会话失效返回 401。无权、离任、其他律所、案件失效和无有效任务均返回 404，不透露任务数量。任务操作审计没有费用字段。

服务端从同一数据库快照读取授权范围、任务级账户、调用与明细。金额单位为人民币元，响应使用六位小数的十进制字符串。时间包含时区。金额计算使用十进制数，不用二进制浮点累加。聚合须保留账期、币种及模式。

## 响应

| 字段 | 口径 |
|---|---|
| `currency` | 当前使用 `CNY`。组件原始费率另见调用明细。 |
| `reserved`、`pending`、`settled` | 当前授权任务的未结预占、其中待核部分和净结算额。任务只计算一遍。待核已包含在预占中。 |
| `settled_by_mode` | 按执行模式分别列出净结算额。模拟演算 `simulation` 不产生供应商费用。本机 `local` 可采集资源，云端调用费为零。未出现的模式不补值。 |
| `tasks[]` | 每个任务的 `firm_id`、`case_id`、`run_id`、`period_key`、`ceiling`、`reserved`、`pending`、`settled`、`available`、`warning`。可用额为任务上限扣除已结和未结预占。真正执行前仍须通过律所、案件、任务三层预算，不对外披露其余案件余额。 |
| `entries[]` | 每笔流水都带任务范围与账期，以及 `id`、可空的 `call_id`、`event`、`amount`、`meter`、`quantity`、`occurred_at`、`mode`、可空的 `model` 与 `reversal_of`，按发生时间排序。 |
| `calls[]` | 每个物理调用一行，按 `call_id` 与流水关联。保留任务范围、尝试、执行环境、模型、组件费率、耗时和结果关联。计量项有多行时，调用次数与耗时仍只计算一次。 |
| `adoption`、`unavailable` | 采纳记录尚未接入，`adoption.status` 为 `not_connected`，`cost_per_finding` 为 `null`，附不可用原因。问答轮次未接入。无采样条件的本地资源由对应调用的 `unavailable` 列明原因。 |

V0.5 案件任务限于合成演算与本地处理。模型连通性实测没有案件归属，只能通过[独立探测台账](../../apps/model-gateway/CLOUD.md)的 `ai-usage` 核对。测试中用离线构造的 `synthetic` 和 `business` 调用验证分组与重试，不会使真实付费请求进入案件流程。禁止将模拟金额或预占金额当成供应商实扣。

## 记账与恢复

- 费率按版本、生效时间、单位、币种和环境绑定到组件。以计量上界乘单价，合计预占向上舍入到百万分之一元。没有可靠上界时不允许送出付费请求。输入总量中已有缓存命中量，计算未命中量时先扣除命中量。重排文档数、页数等辅助计量不得重复累加供应商费用。
- 同一业务键的预占在律所、案件、任务账户各保留一份，由同一事务依序锁定和更新。一级不足则全部拒绝。相同业务键不能跨任务或改金额。任务额度调整不能提高上级账户上限。预警按已结与预占之和计算，默认阈值为 50%、80%、90%、100%。零额度直接停止新增付费调用。
- 确认发生的费用记 `settle`。受理或扣费不明时，先在独立提交的事务按原物理调用号记 `pending`，取消只能 `release` 确定未用的部分。回执恢复时，内部函数 `reconcile(db, run, call, amount, metrics)` 在同一保存点中记录 `confirm`、清理余额 `clear` 并补记用量。金额必须明确，已确认免费可以填 0。失败时回滚整组变更，保留原待核，重放时不调用模型。此函数不向网页开放。
- 同一调用、事件及计量项重复到达时只记一次，即使重放更换了消息键。金额、调用或数量冲突返回 `KEY_CONFLICT`。第二次实际发送须使用新的物理调用号。失败调用若收费也保留费用，合格业务结果只关联被接受的尝试。
- 更正已结费用使用 `reverse` 追加原额负数记录，`reversal_of` 关联原始结算。每笔最多冲正一次，原始流水和费率保留。核对净结算时将 `settle`、`confirm` 和带符号的 `reverse` 相加。待核等于 `pending` 减去 `confirm` 和 `clear`。未结预占等于 `reserve` 减去 `settle`、`confirm`、`release` 和 `clear`。用量事件 `usage` 的金额恒为零。

## CD-01 至 CD-08 字段映射

| 模块 | 数据来源和限制 |
|---|---|
| CD-01 总览 | `tasks[]` 的上限、可用、已结、未结、待核和预警。案件汇总与执行模式分组分别展示。 |
| CD-02 趋势 | 账期 `period_key` 和流水时间 `occurred_at`。跨月补记保留任务原账期，按实际发生时间追溯。 |
| CD-03 模型 | `calls[]` 的 `provider`、`model`、`version`、`capability`、`component_id`、`environment`、`rate`、`unit`、`currency`、`effective_at`。缺失的费率字段保持空值。按调用号关联 `input_tokens`、`cached_tokens`、`output_tokens` 等用量。 |
| CD-04 案件 | `firm_id`、`case_id`、`run_id`。权限过滤在聚合之前完成，不能凭此接口汇总其他案件。 |
| CD-05 业务 | `stage`、`capability` 与 `pages`、`seconds`、`documents` 等计量项。问答轮次暂不可用。 |
| CD-06 本地 | `mode=local` 的 `elapsed_ms` 与 `cpu`、`cuda`、`texts`、`vectors`、`batch_size`、`rss_bytes`、`peak_cuda_bytes` 等实采项。 |
| CD-07 投入产出 | `run_id`、`unit_id`、`attempt_id`、`result_id` 仅表示业务关联。律师采纳及发现去重未接入，不能以成功调用数代替采纳数或推算节省额。 |
| CD-08 明细 | `entries[].id`、`call_id`、`reversal_of` 与调用的 `sent_at`、`finished_at`、`outcome`。供应商请求标识留在受控运行记录中，响应不包含密钥、外部请求正文和原始回执。 |

可在业务环境使用 `python -m pytest -q tests/test_ai_billing.py tests/test_ai_storage.py tests/test_ai_dispatch.py tests/test_ai_web_api.py` 复测隔离账本、并发、补记、汇总与核权。测试不发送云端模型请求。
