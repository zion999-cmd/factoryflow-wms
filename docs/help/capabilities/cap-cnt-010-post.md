# 过账盘点调整（CAP-CNT-010）

- **Capability ID**：CAP-CNT-010
- **契约版本**：1.1.0
- **风险级别**：write

## 用途

把已批准的调整经**统一过账引擎**写入库存：一条 `count_adjustment` 不可变流水（带该身份的容器时同时记容器并复核其装载限制）。重放同一调整不重复过账。**盘点不能绕过其他保护**：实物或库位存在其他未结冻结（异常/质量保护）、调减会使在手低于已预占、容器不在盘点库位、计划已取消或关闭时一律拒绝。

## 使用条件

- 调整状态 `approved`，所属计划仍在盘点中
- 调用方持有 `count.post`

## 操作结果

- `count_adjustment` → `posted`，差异 → `closed`；库存流水一条（`movement_type=count_adjustment`）
- 重放返回 `replayed=true`；审计 `count.adjustment_posted`

## 常见错误及原因

- `COUNT_RULE_VIOLATION`：未经批准的调整、计划已关闭/取消
- `CONFLICT`：存在其他冻结、调减低于已预占数量、容器不在盘点库位

## 权限要求

`count.post`

## 业务风险

medium

## 相关契约

`CAP-CNT-009`（审批）、`CAP-CNT-011`（关闭）。
