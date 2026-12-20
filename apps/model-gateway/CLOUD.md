# V0.5 云端模型连通性验收

此入口只供本机操作员验收。常规启动、网页、任务消费者和离线测试均不发起云端模型请求。BGE-M3 本机推理另见 [BGE-M3.md](BGE-M3.md)。

## 检查和执行

先从仓库根目录运行 `.\scripts\axis.ps1 ai-usage`。命令读取独立测试台账，执行离线协议检查，未建库时显示零次提交。不启动本地向量引擎。配置缺项仅返回字段名，`protocol=ok` 仅说明内置样本的请求构造与模拟回执验证通过。

只有获准的操作员才可在本次验收环境中执行下列命令。它可能产生费用。

```powershell
.\scripts\axis.ps1 ai-probe -Approval V05-SYNTHETIC-ONLY
```

确认参数只对本次进程有效。命令结束后探测自动关闭，不写入开关。再次运行只会尝试从未占用过的项目，已受理的 ASR 仅可按原任务号免费查询。错误、超时、无响应与结果不合格均不自动重试，不调用备用模型。命令返回 0 表示六项检查均通过，1 表示有项目未确认，2 表示未执行或运行中断。中断后先运行 `ai-usage` 核账。

业务环境可在仓库根目录用 `python -m scripts.ai_probe usage` 或 `python -m scripts.ai_probe probe -Approval V05-SYNTHETIC-ONLY` 调用同一入口。需使用业务虚拟环境，`PYTHONPATH` 包含仓库根目录及 `apps/business-api`。Windows 首选 `apps/model-gateway/.venv`，若主环境尚未安装 Pillow 则使用本机已有的独立 `.local/gateway-cpu`。两个环境使用相同的网关代码、批次和限额。

## 范围和费率

批次 `caseaxis-v05-six-models-20261220` 固定为六个物理模型，最多六次提交，合计上限 0.10 元。下表为 2026 年 12 月 20 日北京时间的按量公开价和固定样本的预占上界。文本费率按每百万 Token 计。价格复核日外不允许新提交，旧调用可补记回执。

| 用途 | 模型和官方参考 | 合成样本与核对项目 | 单价 | 最高预占人民币 |
|---|---|---|---|---:|
| L0，L2 共用连通记录 | [deepseek-flash](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/) | L0 只回复数字 42，L2 单独离线检查 | 周日输入 1 元、命中缓存 0.02 元、输出 4 元 | 0.006912 |
| L1 | [glm-5.3-flashx-legal](https://docs.z.ai/guides/overview/pricing) | 提取合成借款金额 42 | 输入 0.37 美元、命中缓存 0.075 美元、输出 1.25 美元 | 0.009178 |
| L3 | [glm-5.4](https://docs.z.ai/guides/overview/pricing) | 简单算术，只回复 42 | 输入 1.4 美元、命中缓存 0.26 美元、输出 4.4 美元 | 0.034304 |
| 重排 | [qwen3-rerank](https://help.aliyun.com/zh/model-studio/rerank) | 水果和三个候选，核对完整索引、分数和首位 | 输入 0.5 元 | 0.001024 |
| OCR | [qwen-vl-ocr](https://help.aliyun.com/zh/model-studio/qwen-vl-ocr-api-reference) | 内存绘制单页 336 × 112 像素图片，校验 4268 | 输入 0.3 元、输出 0.5 元 | 0.002490 |
| ASR | [paraformer-v2](https://help.aliyun.com/zh/model-studio/paraformer-recorded-speech-recognition-restful-api) | 16 kHz 单声道合成短句，校验星期三及时间戳 | 每秒 0.00008 元 | 0.000800 |
| 合计 | | | | **0.054708** |

[百炼北京地域定价](https://help.aliyun.com/zh/model-studio/model-pricing)按本轮固定模型核对。仅使用 [DeepSeek 官方接口](https://api-docs.deepseek.com/zh-cn/)、[Z.AI 国际按量接口](https://docs.z.ai/api-reference/llm/chat-completion)与阿里云百炼北京端点。网关只读项目上一级的 `.env`，逐项核对 `DEEPSEEK`、`ZAI`、`DASHSCOPE` 各自的 `_API_KEY`、`_BASE_URL` 与 `MODEL_<用途>`。不允许配置其他地址、指定文件、附加提示词、读取任意 URL 或切换计费渠道。

固定文本和重排样本留出 2,048 输入 Token，OCR 留出 8,192 输入 Token。Flash 和 OCR 在请求中限制输出 64 Token，GLM 限制 128 Token。ASR 只经固定 SHA-256 校验的 3.215 秒本机合成 WAV，按最多 10 秒预占。输入上界依据固定样本大小保守设置，供应商最终用量以回执为准。超出上界或缺乏可核用量时保留原预占并标待核。

人民币估算采用六位小数向上取整。Z.AI 按[中国银行外汇牌价](https://www.boc.cn/sourcedb/whpj/?target=_blank)在 2026 年 12 月 18 日 23 时 50 分 45 秒的美元卖出价 6.7234 折算，预占按每美元 10 元。Flash 以人民币公开价估算，预占取高峰人民币价格与[高峰美元价格](https://api-docs.deepseek.com/quick_start/pricing/)按上述预占汇率换算后的较大值。未扣充值优惠或免费额度，回执估算需与供应商账单另行核对。

## 隔离和核账

- 业务命令使用 `Runtime` 连接固定隔离库 `caseaxis_test_ai_probe`。仅正式启用命令才创建并升级该库。测试费用独立于案件台账。数据库与供应商配置分属不同进程，匿名管道仅传递能力、限额、调用编号、ASR 任务号、状态与脱敏计量信息。
- 数据库会话锁防止并发启动。每次预占另持事务锁，核验批次、能力、物理模型及上限，再独占创建 `.local/<批次>/<用途>.lock` 并持久提交 `ai_probe`。两处都成功才放行。锁与库不一致时停止，禁止清理任一侧以恢复额度。
- 临时音频只接受[百炼临时私有上传](https://help.aliyun.com/zh/model-studio/get-temporary-file-url)的北京 OSS 地址、私有 ACL 及禁止覆盖的策略。厂商说明临时对象 48 小时后清理。任务受理后先登记原任务号，轮询只发 GET。不得改用公开上传、转存外部链接或重新提交。回执链接、签名、正文、密钥和请求头均不入库。
- `reserved_cny` 是保留但尚未确认送达的额度，`pending_cny` 是回执待核占额，`estimated_cny` 按真实用量和公开价估算。三项与 `remaining_cny` 之和为 0.10 元。费用核对使用 `call_id`、`request_id`、`usage`、`rate_version`、`amount`、`currency` 和 `fx`。同一回执重放不重复扣费。已判定费用的失败响应也要计量。
- `blocked` 表示提交前受阻，`pending` 表示已送出但费用待核，`failed` 表示回执有可计费用量且输出校验失败，`ok` 表示该合成样本检查通过。权限或费率问题应先核对配置、账号与官方定价。未获得新许可前禁止补发。

## 离线回归

在仓库根目录运行以下命令。数据库回归使用项目测试夹具创建的临时库，不会插入批准批次。网关测试拦截传输并使用内置仿真凭据。

```powershell
$env:PYTHONPATH="$PWD\apps\business-api;$PWD"
.\apps\business-api\.venv\Scripts\python.exe -m pytest -q tests/test_ai_probe.py
Push-Location apps/model-gateway
.\.venv\Scripts\python.exe -m pytest -q tests/test_cloud_probe.py tests/test_cloud_policy.py
Pop-Location
```
