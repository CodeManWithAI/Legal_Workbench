# Spec Delta

## MODIFIED Requirements

### Requirement: 七个独立测试账号与初始案件权限
系统 SHALL 为主办律师 `lead`、协办律师 `counsel`、律师助理 `assistant`、律所管理员 `admin`、系统运维 `ops`、接任律师 `successor` 和无本案权限的律师 `observer` 提供独立测试身份。案件可见范围取决于有效的案件成员关系。

#### Scenario: 逐一核对账号身份
- **GIVEN** 七个预置账号分别设置了各自的密码
- **WHEN** 各账号独立登录、查询本人会话并退出
- **THEN** 每个会话返回本人的账号及对应角色，`observer` 显示为“律师”。退出成功后原会话不能再获取案件数据

#### Scenario: 仅主办可以查看初始模拟案件
- **GIVEN** 仅初始化了一宗模拟案件，成员关系未调整
- **WHEN** 七个账号分别进入“我的案件”
- **THEN** `lead` 能查看该案及其概览，并以当前主办身份管理该案，其他六个账号各自得到空列表，直接访问该案返回 404
- **AND** `admin` 和 `ops` 没有额外管理入口，`successor` 不因角色名称自动接手案件

#### Scenario: 主办资格与既有案件权限分离
- **WHEN** 具备主办资格的 `successor` 在未接手初始案件时登录
- **THEN** 可以新建自己主办的案件，但看不到初始案件。`observer`、`admin` 和 `ops` 均无建案或管理入口
- **AND** 接任后只增加所接案件的访问资格，其他案件和账号的登录资格不变
