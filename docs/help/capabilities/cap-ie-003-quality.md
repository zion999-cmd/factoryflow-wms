# CAP-IE-003 — 质量状态转换

**契约版本：** 1.0.0
**副作用级别：** write（`write:stock`；高风险转换需审批）
**权限：** `return.quality`

## 动作

| `action` | 说明 |
|---|---|
| `convert` | 守恒身份转换：`-q@旧身份 / +q@新身份`，记录来源、审批与命令 |
| `history` | 质量转换历史（按仓库/物料/货主） |
| `set_rule` | 返回当前合法转换表（只读） |

## 规则

- 状态词汇沿用 `AVAILABLE` / `QUARANTINE` / `BLOCKED`，**不新增平行状态体系**。
- 合法转换：`AVAILABLE↔QUARANTINE/BLOCKED`、`QUARANTINE/BLOCKED→AVAILABLE`。
- 高风险转换（隔离/冻结→可用、可用→冻结）**必须提供审批**。
- 预占或冻结中的库存不得转换质量状态（先释放）。
- 转换使用守恒过账，**不直接修改 `quality_status`**；非 `AVAILABLE` 库存不得进入分配/补货。
