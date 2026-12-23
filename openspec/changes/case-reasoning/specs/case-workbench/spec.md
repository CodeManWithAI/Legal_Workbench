# Spec Delta

## ADDED Requirements

### Requirement: 案内核对法律要件

工作台 SHALL 在案件内向主办提供法律分析入口，支持查看矩阵、核对正反证据来源、核查缺口、记录判断与进入补证。

#### Scenario: 依据回查
- **WHEN** 主办从矩阵选择证据
- **THEN** 可定位本案原文并返回，未覆盖和待核内容明显区分

#### Scenario: 未授权访问
- **WHEN** 无权成员或未升级环境访问
- **THEN** 不提供可执行的分析操作，不以演练数据填充
