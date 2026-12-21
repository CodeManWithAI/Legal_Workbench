# 案轴本地文档解析器

独立的 Python 3.12 工具，按一次请求一个进程工作。原件由业务 API 在服务端核权、通过安全检查并核对摘要后提供。工具不接收路径、URL、模型名、密钥或数据库连接。它不写业务数据。上游负责租约、最小环境、进程资源限制、调用时限、版本、撤权、结果持久化和计量。

## 安装和复测

在仓库根目录执行以下命令。安装阶段需要网络下载公开依赖。正常解析使用随软件包提供的本地权重，无需下载器或云端凭据。

```powershell
$env:UV_CACHE_DIR = "$pwd\.local\parser-cache"
uv venv .local/parser-venv --python 3.12
uv pip install --python .local/parser-venv/Scripts/python.exe --require-hashes -r apps/document-parser/requirements.lock
uv pip install --python .local/parser-venv/Scripts/python.exe pytest==9.2.0 ruff==0.17.8
.local/parser-venv/Scripts/python.exe -I apps/document-parser/install_structure.py
.local/parser-venv/Scripts/python.exe -I -m pytest apps/document-parser/tests -q
.local/parser-venv/Scripts/python.exe -I apps/document-parser/measure.py
.local/parser-venv/Scripts/ruff.exe check apps/document-parser
```

本次环境为 Windows x64、Python 3.12.7。依赖版本和包摘要以 [requirements.lock](requirements.lock) 为准。OpenCV 5.1 与本次识别工具的直线检测返回结构有差异，故固定为 4.12.0.88。测试需要系统中文字体微软雅黑。若依赖损坏，请在停止使用解析工具后保留旧环境作回退，将锁定依赖安装至全新环境，先通过上述测试再切换业务入口。不要更改原有业务库或网关环境。

### 旧版 DOC

另用 LibreOffice 26.8.3 Windows x64 官方 MSI 的项目内管理解包目录，路径为 `.local/parser-office/program/soffice.com`。下载地址为 [Document Foundation 官方发行目录](https://download.documentfoundation.org/libreoffice/stable/26.8.3/win/x86_64/)。本次包名为 `LibreOffice_26.8.3_Win_x86-64.msi`，签名者为 The Document Foundation，SHA-256 为 `0E6918C273EABBDBBD800EE0DACBBF130A14C13C2E4CEC861B06DD59E015BF94`。将下载文件放在 `.local/parser-office.msi`，在干净目标目录执行以下校验和提取。此步骤只向项目目录提取应用文件。

```powershell
$msi = (Resolve-Path .local/parser-office.msi).Path
$sig = Get-AuthenticodeSignature -FilePath $msi
if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notlike 'CN=The Document Foundation,*') { throw '签名无效' }
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $msi).Hash -ne '0E6918C273EABBDBBD800EE0DACBBF130A14C13C2E4CEC861B06DD59E015BF94') { throw '摘要不匹配' }
$dest = Join-Path $pwd '.local\parser-office'
$process = Start-Process -WindowStyle Hidden -Wait -PassThru -FilePath msiexec.exe -ArgumentList @('/a',('"' + $msi + '"'),'/qn','/norestart',('TARGETDIR="' + $dest + '"'))
if ($process.ExitCode -ne 0) { throw '提取失败' }
```

转换前检查旧版 Word 主流、加密标记、宏和外部引用，使用单次临时用户目录和最高宏限制，禁用链接更新及自动检查。转换器内部限时 150 秒，业务 DOC 任务限时 180 秒。缺少转换器时显示待补条件。Python 审计钩子拦截 Python 套接字活动，不能代替对原生工具的系统级外网隔离。

旧版 DOC 的表格可能在转换后变成单段。在连续 UTF-16 主文流与转换正文逐段逐字一致、行列规则且无缺格时，按原件单元格分隔符恢复行列，另存转换段落位置，标记 original_cell_marks。其他情形只保留可定位的转换件结构，提示人工核对。原件字节及转换件摘要分别保留，不捏造页码。

## 进程协议

从仓库根运行 `.local/parser-venv/Scripts/python.exe -I apps/document-parser/run.py`。标准输入、输出各一行 UTF-8 JSON，示例请求中的文件是内容为 hello 的 UTF-8 文本。

```json
{"ext":"txt","data":"aGVsbG8=","part":"probe","attachments":[]}
```

- `ext` 为小写无点扩展名，支持 pdf、png、jpg、jpeg、doc、docx、xlsx、txt、json。
- `data` 为原始字节的标准 Base64，部署默认上限 32 MiB。
- `part` 从 probe 开始，多页 PDF 只返回从 1 起的页码字符串清单，调用方为每个页码单独调度。其余输入在 probe 直接返回结果。
- `attachments` 只包含业务服务已重新授权的同案附件收件编号。工具不读取附件内容。缺失或无权编号不会回显。

```json
{"parts":[],"units":[{"kind":"TEXT","text":"hello","location":{"type":"text","line":1,"start":0,"end":5,"byte_start":0,"byte_end":5,"newline":""},"quality":{"method":"NATIVE","confidence":null,"file_type":"TXT","content_type":"正文","rule_version":"local-1","group":1},"candidates":[]}],"issues":[]}
```

| 数据 | 语义 |
|---|---|
| parts | 后续待调度的页码，非 PDF 或无后续分片时为空 |
| units | 原文单元，类别为 TEXT、HEADING、CELL、OCR、MESSAGE、TRANSACTION，单段最长 8000 字符 |
| issues | 每项含 code、detail、severity、location。BLOCK 表示无法使用相关内容，SERIOUS 待律师核实，NORMAL 待整理，INFO 供查看 |
| quality | 提取方式、置信度及依据。没有可靠读数时为 null。OCR 保留引擎、局部变换和坐标逆变换。Excel 保留数值、显示格式、合并及隐藏状态和公式缓存情况 |
| candidates | 仅作建议。每项含 kind、label、value、start、end，字符区间在原文单元内部，允许附加 normalized、role 等字段 |

所有字符区间均按 Python Unicode 码点计数，左闭右开。页、行、列、工作表、段落、表格和消息顺序从 1 计。页框原点位于当前显示方向的左上角。

| location.type | 定位字段 |
|---|---|
| page | page、x、y、w、h，后四项归一化。PDF 另保留 rotation、cropbox。图片应用 EXIF 方向后定位 |
| text | line、start、end，以去除 UTF-8 BOM 后的文本为基准，含 CRLF 两个字符。byte_start、byte_end 按原件字节计，newline 记录实际行尾 |
| paragraph | block 表示正文顺序，path 为标题路径。paragraph 与 table 分别独立编号，表格另有 row、column、span |
| cell | sheet 原名、sheet_index、cell、range、row、column。流水行的 range 覆盖原行，quality.fields 含字段各自位置 |
| message | conversation、message_id、order、field，保存导出记录的原始编号及内容来源。截图以 page 定位 |

## 微信 JSON 导入

[交换样例](wechat-example.json) 是案轴自定义格式，包含时间缺失、序号断档和缺语音的示例。支持 UTF-8 单文件，根字段为 version、conversation、messages，版本必须是 `caseaxis.wechat.v1`。每条消息应完整提供下表中的字段。

| 字段 | 格式 |
|---|---|
| id、sender | 消息稳定编号与发送人原名，均为非空字符串，最长 128 字 |
| order | 同会话内唯一正整数。有断档时提示补查 |
| direction | incoming、outgoing、system、unknown |
| time | 原始时间字符串，未知时为 null |
| type | text、audio、image、video、file、recalled |
| text | 消息原文。无正文的附件使用空字符串，仅按原始类型定位 |
| attachments | 收件 UUID 数组，无附件用空数组。路径及链接作为附件编号会被拒绝 |

不同来源的同名、金额、聊天重叠、序号断档及流水关联由 `apps/business-api/caseaxis/parsing_relations.py` 在已授权单元间比较，不自动合并、去除、确认为身份或认定履约。每笔流水保留交易时间、金额、币种、付款方、收款方、账号、摘要、余额、交易方向九项及各项来源。仅凭同额不建议将两笔交易认定为同一笔。

## 复核范围

独立测试用合成样本。中文图像“还款金额 200000 元”实测识别为“还款金额200000元”，PP-OCRv4 经 RapidOCR 在 CPU 运行。一次独立进程测量耗时 4.38 秒、进程树抽样工作集峰值约 114.9 MiB，三行 TXT 规则候选耗时 0.41 秒、约 23.9 MiB，含进程启动。测量脚本按 20 毫秒间隔查询，结果受本机负载影响。中文 SLANet 经 RapidTable 解析合成流水，首轮未读到“币种”，按表格定位再读后 45 个表格位置均有原文，4 行交易各有九个字段。默认本地权重由软件包提供或由安装脚本按固定摘要下载，业务处理不下载权重。

在仓库根目录向业务环境设置 PYTHONPATH 指向 apps/business-api 及仓库根目录后，运行 `apps/business-api/.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider tests/test_parsing_documents.py --live` 可复测隔离库中的实件收件、来源核对、受理、执行和位置查询。该测试复用收件辅助函数，只替换操作系统防护结果，真实扫描由独立用例验证。样本由 samples.py 在项目内临时目录即时生成。

文本规则只将可指回原文的关键词、字段及说法标记为候选，不能依据相对时间、聊天昵称、同名或金额相等推断事实。识别不稳的文字单独增强再读，两次结果和原件供复核。截图左右方向和重叠提示依赖可见气泡、位置及时间，不允许对语音气泡、图片缩略图进行内容推测。未经专门标注的手写、复杂表格、多栏、非标准日期格式和特殊聊天主题均需要人工核查。工程测试不等同于完整 PRD 质量达标。
