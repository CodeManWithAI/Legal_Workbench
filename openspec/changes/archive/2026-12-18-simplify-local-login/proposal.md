# Proposal
## Why

当前本机 PoC 的双因素设置和逐条启动命令增加了试用成本。根据用户确认，本变更取代 project-foundation 中要求手机验证的部分，既有验收记录保留为历史信息。

## What Changes

- **BREAKING** 密码通过即签发会话。移除动态码、二维码绑定和验证接口，不接入微信。
- 双击启动及停止本机工作台。保留账户权限、案件数据、失败限制、审计和会话保护。
- 七个测试身份分别登录。初始模拟案件仅主办可读，其他账号用于核对角色和案件隔离。

## Capabilities
### New Capabilities
- `desktop-login` 涵盖本机登录体验、七个独立测试账号与双击启停。

### Modified Capabilities
- `user-auth` 用密码直接建立会话，取消第二步验证，保留失败限制、会话保护和审计。
- `local-runtime` 重复初始化和重启后保留密码及案件成员状态。

## Impact
涉及登录页、认证接口、凭据迁移、初始化、Windows 启停、测试和说明，仅限单机 PoC。
