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

文档结构与契约字段一一对应（用途 / 使用条件 / 步骤 / 结果 / 常见错误 / 权限 / 风险 / 版本）。
