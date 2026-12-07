# 业务能力帮助文档（Capability Help）

本目录每份文档对应一个机器可读的能力契约（`contract.documentation_ref`）。
契约与帮助文档必须同步交付（P0004.1 §七）。

| 能力 | Capability ID | 风险级别 |
|------|---------------|----------|
| 查询物料库存 | CAP-MD-001 | read |
| 查询可用量 | CAP-INV-014 | read |
| 查询 HU 内容 | CAP-HU-007 | read |
| 创建库区 | CAP-MD-008 | draft |
| 预占重建（dry-run） | CAP-INV-015 | draft |
| 预占重建（授权 apply） | CAP-INV-016 | **high_risk** |
| 查询入库单据 | CAP-IN-005 | read |
| 创建入库单 | CAP-IN-006 | draft |
| 到货登记 | CAP-IN-007 | draft |
| 收货确认 | CAP-IN-008 | write |
| 差异查询 | CAP-IN-009 | read |
| 差异裁决（拒绝/关闭） | CAP-IN-010 | draft |
| 超收接受（授权） | CAP-IN-011 | **high_risk** |
| 创建上架任务 | CAP-PA-004 | write |
| 分配任务 | CAP-TASK-008 | write |
| 确认任务行（现场事实） | CAP-TASK-010 | write |
| 上架过账（守恒移库） | CAP-PA-005 | write |
| 取消任务 | CAP-TASK-009 | write |
| 查询任务与上架状态 | CAP-PA-006 | read |
| 创建移库任务 | CAP-MV-003 | write |
| 开始位移（在途保护） | CAP-TASK-011 | write |
| 移库过账（守恒） | CAP-MV-001 | write |
| 移库补偿（撤销已过账） | CAP-MV-002 | **high_risk** |
| 暂停/恢复/异常/接管 | CAP-TASK-004 | write |
| 在途停滞诊断 | CAP-TASK-012 | read |
| 创建出库单 | CAP-OUT-001 | write |
| 分配出库需求 | CAP-OUT-002 | write |
| 预占已分配库存 | CAP-OUT-003 | write |
| 拣货确认与过账 | CAP-OUT-004 | write |
| 发运过账 | CAP-OUT-005 | write |
| 取消出库单 | CAP-OUT-008 | write |
| 查询出库单与暂存绑定 | CAP-OUT-009 | read |
| 开立盘点计划（冻结） | CAP-CNT-001 | write |
| 录入实盘结果 | CAP-CNT-002 | write |
| 差异复核 | CAP-CNT-003 | write |
| 审批通过调整 | CAP-CNT-009 | **high_risk** |
| 调整过账 | CAP-CNT-010 | write |
| 关闭/取消盘点计划 | CAP-CNT-011 | write |
| 查询盘点与证据 | CAP-CNT-008 | read |

文档结构与契约字段一一对应（用途 / 使用条件 / 步骤 / 结果 / 常见错误 / 权限 / 风险 / 版本）。
| 序列号管控 | CAP-MD-006 | write / read |
| 库存流水的业务来源追溯 | CAP-INV-001 | read |
| 业务状态与执行历史 | CAP-AUD-003 | read |
| 原始与补偿命令追溯 | CAP-AUD-004 | read |
