# 预占重建（授权 apply）（CAP-INV-016）

- **Capability ID**：CAP-INV-016
- **契约版本**：1.0.0
- **风险级别**：high_risk

## 用途

应用预占重建结果，逐键绝对赋值 `reserved := expected`。高风险操作，必须人工授权。

## 使用条件

- 已用同一快照执行 dry-run 并核查差异
- `approved_mismatch_count` 必须等于观察到的差异数
- 调用方持有 `stock.reconcile.apply`

## 操作步骤

1. 先调用 CAP-INV-015 得到 `mismatch_count`
2. 人工审批
3. 调用本能力，提供 `authorized_by / reason / approved_mismatch_count`

## 操作结果

返回 `run_id / mode=apply / keys_changed / outcome`；成功路径的审计与 apply 同事务。

## 常见错误及原因

- `VALIDATION_ERROR`：缺少授权人/原因，或审批数与实际差异不符
- `DATA_INTEGRITY_ERROR`：`expected > on_hand`，无条件中止

## 权限要求

`stock.reconcile`、`stock.reconcile.apply`

## 业务风险

**high**：错误应用会导致超发或错锁库存

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 中 `CAP-INV-016`。
