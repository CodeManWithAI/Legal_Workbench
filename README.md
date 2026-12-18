# 案轴 CaseAxis · 法律诉讼工作台

## 在这台电脑上使用

1. 双击工程根目录的 **启动案轴.bat**，等浏览器自动打开。启动窗口会自行关闭。
2. 输入账号 `lead` 和你设置的密码，点击「登录」即可进入「我的案件」。如果浏览器没有弹出，请打开 [本机登录页](https://127.0.0.1:17443/login)。
3. 用完后先在右上角「退出登录」，再双击 **停止案轴.bat**，这会停止案轴前后端及三个数据容器，保留案件、密码和数据卷。关闭浏览器不会自动停止服务。

重复双击启动会复用正在运行的工作台。Docker Desktop 未运行时启动脚本会尝试拉起它，冷启动请稍候。首次初始化空演示库时，启动窗口会要求输入两遍主办账号的密码（12 至 512 位），输入时字符不回显。已有密码不会被覆盖。请为本机 PoC 单独设置密码，不要用于其他系统。

## 本次范围

[简化登录与启停](openspec/changes/simplify-local-login/proposal.md) 根据用户确认调整 [原方案](openspec/changes/project-foundation/design.md) 和 [PRD V3.8](../开发参考文档/案轴CaseAxis_产品需求文档PRD_V3.8_PoC验证版.md) 所述首版登录流程。仅使用账号密码，不要求手机验证器或微信。旧版报告只记录当时的行为。

本地 PoC 只读展示一宗合成案件。主办 lead 可打开案件，其余三名预置成员为助理 assistant、接任律师 successor 和无权成员 observer。他们没有预置密码和案件权限。若另需验证无权场景，可在本机 PowerShell 运行 `.\scripts\axis.ps1 password observer` 单独设置其密码。重复执行不能重置已有账号。没有开放注册接口。

## 排查

- 连续五次错误密码会限制登录十五分钟。最多同时登录三台设备，空闲满三十分钟或登录满十二小时后重新认证。退出后，多标签页清空旧案。电脑共享使用时务必主动退出，停止服务会保留 Redis 数据。
- 页面提示服务异常时，先运行 `.\scripts\axis.ps1 check` 或重新双击启动。诊断检查数据库事务、临时键到期和私有桶读写。出现 503 时先恢复服务再重试。审计可用错误页请求号在 identity_audit 中核对，日志位于 `.local/workbench.err.log`。
- 网页 17443、API 18080、PostgreSQL 25432、Redis 16379、MinIO 19000 和控制台 19001 均绑定回环地址。端口冲突请先停止案轴再改 `.local/caseaxis.env` 中对应端口。不要删除或分享该文件。请勿将本机版本开放到公网。
- 仅使用案轴专用 Docker 项目 caseaxis-poc。停止时不会退出 Docker Desktop 或清理其他项目。若 Docker 引擎无法启动，请打开 Docker Desktop 查看状态后重试。
- 所有脚本由当前 Windows 用户在本地运行，不需要修改系统执行策略。若组织策略禁止运行脚本，请联系管理员。

## 开发环境首次安装

已配置好的电脑无需重复安装。新机器需要 Node 24、npm 11、Python 3.12、uv、Docker Desktop（Linux 容器及 Compose）及用于自动化测试的 Chrome。在工程根目录运行下列命令。

~~~powershell
.\scripts\axis.ps1 init
Get-PfxCertificate .local\localhost.cer | Format-List Subject,Thumbprint,NotAfter
~~~

核对本机生成的 CaseAxis localhost 服务器证书后，执行下一条命令，将该非 CA 证书加入当前用户信任库。证书只用于 localhost 与 127.0.0.1，有效期 90 天。完成后双击启动脚本。

~~~powershell
Import-Certificate -FilePath (Resolve-Path .local\localhost.cer) -CertStoreLocation Cert:\CurrentUser\Root
~~~

停用或换证时在 certmgr.msc 中按指纹移除旧证书。过期换证时仅归档 .local 中的 localhost.cer 和 localhost.key，重新初始化并核对新证书。务必保留配置文件和数据卷。

## 验收与开发

[本次变更清单](openspec/changes/simplify-local-login/tasks.md) · [验收报告](tests/reports/simplify-local-login.md) · [接口约定](contracts/api/README.md) · [历史报告](tests/reports/project-foundation.md)

~~~powershell
npm.cmd --prefix apps/web run build
.\scripts\axis.ps1 test
.\scripts\axis.ps1 verify
~~~

test 运行后端、契约和预检测试。verify 加跑真实 Chrome，使用测试数据库、独立 Redis 前缀和临时浏览器配置。仅在没有其他人使用案轴时执行下面的全套回归，其中包含三个数据容器的短暂停机和恢复。

~~~powershell
$env:PYTHONPATH="$PWD\apps\business-api;$PWD"
$env:PYTHONUTF8="1"
.\apps\business-api\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --tb=line --show-capture=no tests --live --outages
~~~

数据库升级保留旧账号的哈希和启用状态，旧加密字段不再用于验证，新账号无需动态码密钥。旧版服务不能识别纯密码账号，回退请使用对应版本的备份。
