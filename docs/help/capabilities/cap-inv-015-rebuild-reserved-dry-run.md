# 预占重建（dry-run）（CAP-INV-015）

- **Capability ID**：CAP-INV-015
- **契约版本**：1.0.0
- **风险级别**：draft

## 用途

按开放预占记录重算 `reserved`，并报告每一处差异。**dry-run 不写余额**，可安全重复调用。

## 使用条件

- 预占记录一致
- 调用方持有 `stock.read` 与 `stock.reconcile`

## 操作步骤

1. 可选提供 `warehouse_id`、`threshold`
2. 调用能力
3. 阅读 `mismatch_count` 与差异明细

## 操作结果

返回 `run_id / mode=dry_run / keys_checked / mismatch_count / outcome`，并写入一条 `reservation_rebuild_run` 运行记录。

## 常见错误及原因

- `DATA_INTEGRITY_ERROR`：存在 `expected > on_hand`（数据损坏，无条件中止）

## 权限要求

`stock.read`、`stock.reconcile`

## 业务风险

low：不修改余额

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 中 `CAP-INV-015`。
