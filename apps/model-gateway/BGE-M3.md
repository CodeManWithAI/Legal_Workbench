# 案轴本地中文向量模型

适用版本为 V0.5。网关在自己的 Python 进程内运行 FlagEmbedding 和 PyTorch。仅向量化使用这个本地引擎，云端费用记为零，机器资源使用量另记。使用原版 BGE-M3 的稠密向量头。不会启动 Ollama、连接推理端口、下载缺件、读取卷宗或调用其他供应商。

## 部署与离线核对

在项目根目录用 PowerShell 执行。网关的 Python 3.12 依赖由 `apps/model-gateway/uv.lock` 固定，不装入业务 API 的环境。Windows x64 默认安装支持 CUDA 12.6 的 PyTorch，CPU 可在同一个环境运行。首次在准备机器同步依赖需要下载较大的 wheel。

```powershell
$env:UV_CACHE_DIR = "$PWD\.local\uv-cache"
uv.exe sync --locked --project apps/model-gateway --python 3.12
uv.exe pip check --python apps/model-gateway/.venv/Scripts/python.exe
```

将 [BAAI/bge-m3 固定版本](https://huggingface.co/BAAI/bge-m3/tree/5617a9f61b028005a4858fdac845db406aefb181) 中 [校验清单](gateway/bge-m3.sha256) 列出的 12 个运行文件按原目录结构准备在 `.local/models/bge-m3/`，保留 `1_Pooling/config.json` 子目录。可附带说明文件。避免混入其他权重或适配器。项目内的模型文件、虚拟环境、依赖缓存和本机凭据均不纳入 Git。

离线部署时，预先提供同平台的 Python 3.12、uv、依赖缓存和上述模型目录。在目标机使用相同缓存设置，向 `uv.exe sync` 的命令追加 `--offline --no-python-downloads`。启动时按本地清单验证 SHA-256，禁用模型仓库网络请求和远程模型代码。主权重校验只在加载时执行。换版前应停止接单、结束在途任务并单独准备新版本。切换时同时更新清单和模型，重启网关后核对新版本标识，不可继续使用旧索引或跨版本缓存。

若 Windows 机器的依赖缓存中缺少大体积的 CUDA 包，可把锁文件列出的 PyTorch 原版 wheel 单独放在项目内的 `.local/gateway-wheels/`。其余依赖仍须提前缓存。沿用上面的缓存配置，按以下顺序核对和安装。

```powershell
$wheel = '.local/gateway-wheels/torch-2.8.0+cu126-cp312-cp312-win_amd64.whl'
$sha = 'f6c79eac0018f9d131479ee1b7a68edb030619a316bfbc69275043aa4f338e4c'
if ((Get-FileHash -LiteralPath $wheel -Algorithm SHA256).Hash -ne $sha) { throw 'PyTorch 校验失败' }
uv.exe sync --locked --offline --no-python-downloads --python 3.12 --project apps/model-gateway --no-install-package torch
if ($LASTEXITCODE -ne 0) { throw '依赖缓存不完整' }
$py = "$PWD\apps\model-gateway\.venv\Scripts\python.exe"
uv.exe pip install --offline --no-index --find-links .local/gateway-wheels --no-deps --python $py 'torch==2.8.0+cu126'
if ($LASTEXITCODE -ne 0) { throw 'PyTorch 安装失败' }
uv.exe sync --locked --offline --no-python-downloads --python 3.12 --project apps/model-gateway
uv.exe pip check --python $py
```

## 受控测试

单独在测试终端执行，不需要配置云模型密钥。CPU 和 GPU 测试分两次依次运行，每个测试进程只持有一个模型实例。运行前停止其他占用大量显存的测试，避免测试之间竞争资源。

```powershell
$py = "$PWD\apps\model-gateway\.venv\Scripts\python.exe"
$env:PYTHONUTF8 = '1'
$env:OMP_NUM_THREADS = '4'
$env:CASEAXIS_EMBEDDING_QA = 'cpu'
& $py -B -m pytest -q --tb=short -s -p no:cacheprovider apps/model-gateway/tests/test_embedding.py
$env:CASEAXIS_EMBEDDING_QA = 'cuda'
& $py -B -m pytest -q --tb=short -s -p no:cacheprovider apps/model-gateway/tests/test_embedding.py
$env:CASEAXIS_EMBEDDING_QA = 'limited'
& $py -B -m pytest -q --tb=short -s -p no:cacheprovider apps/model-gateway/tests/test_embedding.py -k cuda_memory_limit
Remove-Item -LiteralPath Env:CASEAXIS_EMBEDDING_QA
```

- 日常测试未设置设备时跳过真机加载，其余场景覆盖输入拒绝、校验失败、并发加载、版本隔离和模拟显存不足。真机测试在进程内禁止建立网络连接，显式指定 CUDA 时不能静默回退到 CPU。
- `limited` 专用进程对本进程的 PyTorch 缓存分配器设 128 MiB 显存上限，验证自动模式下 GPU 容量不足时的 CPU 重载和推理。退出前恢复原额度。
- 18 段合成材料覆盖资金方向、债务承认、催告送达、付款延期、担保方式和退汇。6 条查询各指定一个目标。输出 `ranks` 为目标在 18 条候选中的名次，从 1 开始。`hits` 为每次首位候选的数组索引，从 0 开始。初始回归基线为 5 个首位命中、6 个前三命中。该样本只用于本地检索回归。
- 两种设备都用真实分词器检验 8192 Token 上限，含特殊标记。为降低 CPU 测试峰值，默认另用 96 Token 的测试窗口执行多片推理。CUDA 真机测试执行完整长输入。CPU 全窗口推理可在资源充足时另设 `CASEAXIS_FULL_WINDOW=1`。
- 按设备分别记录冷加载秒数、批次数与每批大小、输入 Token 总量、向量数量和耗时。`rss_bytes` 是完成时进程驻留内存，`peak_cuda_bytes` 是本次推理的 PyTorch 峰值显存分配。CPU 的显存指标为空。

## 2026-12-20 本机验收记录

固定样本见 [离线回归用例](tests/test_embedding.py)。在本机独立 Python 3.12 环境按同一份 [权重及分词文件清单](gateway/bge-m3.sha256) 加载模型。测试时 Ollama 未运行，测试进程的 Python 套接字连接被阻断。每个进程内重复加载返回同一个已加载的实例。下表统计的 24 条输入共 528 Token，分 8、8、8 三批，均得到 24 条有序、有限、归一化的 1024 维向量。单条与对应批量向量余弦相似度超过 0.999。所有本地调用的云端费用为零。

| 设备与精度 | 冷加载 | 24 条推理 | 进程驻留内存（字节） | 推理峰值显存（字节） | 长输入验证 |
|---|---:|---:|---:|---:|---|
| Ryzen 7 6800H，FP32，PyTorch 2.8.0+cpu | 34.38 秒 | 9181.19 毫秒 | 2,016,444,416 | 不适用 | 8192 窗口复核分词和覆盖。96 窗口实跑两片，各 93 Token |
| RTX 3060 Laptop 6 GB，FP16，PyTorch 2.8.0+cu126 | 127.38 秒 | 2636.97 毫秒 | 1,025,814,528 | 1,152,414,720 | 8192 窗口实跑两片，8163 和 1443 Token |

两次测量均使用 4 个 OpenMP 线程。CPU 单独使用 PyTorch 的 CPU 构建，GPU 使用项目锁定的 Windows 构建。GPU 冷加载时主机可用内存一度低至约 450 MB。冷加载、单次推理和高负载下的实际耗时应区分记录。GPU 长输入另计两批，每批一片，全程 947.54 毫秒，峰值显存 1,330,943,488 字节。按字符偏移拼接两片可完整恢复原文。

显存受限实测将本进程 PyTorch 分配器上限设为 128 MiB。自动模式加载时触发 `GPU_CAPACITY`，切换至 CPU FP32，单条 33 Token 生成一个归一化的 1024 维向量。含冷加载、回退和推理共 42,631.63 毫秒，结束时进程驻留内存为 3,419,566,080 字节，云端费用为零。测试退出前恢复原上限。另用异常注入验证批中显存不足时先缩批、再整批重算，丢弃此前精度的部分结果。

两种设备使用相同的文件清单摘要 `28080907748708074e70ae819e837f47eadb6feb6fc0846a188ee16325618b79`、FlagEmbedding 1.3.5、tokenizers 0.21.4、CLS 池化与 L2 归一化。精度不同，缓存版本分开。

按归一化向量的点积在全部 18 段中排序。两种设备的首位均命中 5/6，前三均命中 6/6。下表用材料下标标明唯一一次误排。第 2 问目标是“钱我收到了，还差你三万块，下个月一定还清”，模型把催告函签收回执排在它之前。签收催告函不能单独说明借款人承认欠款。本次小样本结果仅作回归基线，不推断真实案件中的准确率。

| 查询主题 | 目标下标 | 首位下标 | 目标名次 |
|---|---:|---:|---:|
| 借款转账方向 | 0 | 0 | 1 |
| 承认尚有欠款 | 3 | 7 | 2 |
| 催告通知送达本人 | 7 | 7 | 1 |
| 尾款延期 | 9 | 9 | 1 |
| 连带责任保证 | 12 | 12 | 1 |
| 交易款项退回 | 16 | 16 | 1 |

## 调用及故障处理

任务须先通过网关的授权和固定合成样本校验。进程内使用 `gateway.embedding.get_engine()` 获取唯一的常驻实例，调用 `load()` 完成冷加载后再计单次推理时限。普通状态查询 `status()` 不加载权重，缺件时 `missing_files` 列出缺少的相对文件名。模型版本包含运行文件清单摘要、分词与推理实现版本、池化方式、归一化方式、维度和精度。缓存复用还须核对律所、案件、授权和输入版本。

`embed(texts, expected_version=...)` 按输入顺序返回归一化的 1024 维向量，每个向量对应一项 `segments`。位置按 Python Unicode 字符计，`source` 为从 0 开始的输入序号，`[start,end)` 为左闭右开范围。优先在句子边界切分，再对每段重新分词复核。无法安全拆分时整次受阻，绝不静默截断。只允许一条输入一个向量的场景可用 `encode`。诊断时仅输出状态和必要计量字段，禁止记录输入、返回向量和底层异常正文。

| 状态或故障 | 处置 |
|---|---|
| MODEL_MISSING、MODEL_UNVERIFIED | 暂停向量化，核对目录和已发布清单。保留其他任务，不自动改走云端 |
| GPU_UNAVAILABLE | 自动模式使用 CPU FP32。显式要求 GPU 的测试保持受阻 |
| CPU_CAPACITY | 暂停向量化，待本机可用内存恢复后再重试 |
| REDUCED_BATCH、GPU_CAPACITY | 初始批量 8，按长片和显存缩批。自动模式下单片仍不足时释放 GPU 实例，用 CPU 重新加载并按新精度重算本次。已绑定版本不一致则拒绝生效 |
| MODEL_VERSION_CHANGED | 在业务端重新核对输入、版本与索引，不拼接旧向量 |
| UNSPLITTABLE_INPUT、SEGMENT_MAP_REQUIRED | 使用支持来源映射的接口或调整输入，禁止截断返回 |
| INVALID_EMBEDDING、LOCAL_INFERENCE_FAILED | 隔离异常结果，核对权重、运行环境和实际资源后再恢复 |
