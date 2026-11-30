# 在途停滞诊断（CAP-TASK-012）

- **Capability ID**：CAP-TASK-012
- **契约版本**：1.0.0
- **风险级别**：read

## 用途

对"没有到达"的移动说明**我们不知道什么**：保护了多久、保护了多少、
账面位置在哪。**绝不**据此判定到达、丢失或完成。

## 使用条件

- 任务存在
- 调用方持有 `task.read`

## 操作步骤

1. 给出 `task_id`
2. 调用能力

## 操作结果

```json
{
  "diagnosis": "awaiting_verification | no_stall_detected",
  "stalled_transits": [{"qty": "…", "age_minutes": 180, "quantity_source": "FREE"}],
  "book_positions": {"1": {"book_location_id": …, "book_on_hand": "50"}},
  "concludes_arrival": false,
  "concludes_loss": false,
  "recommended_actions": ["pause", "reconcile", "verify_on_site"]
}
```

`concludes_arrival` / `concludes_loss` **恒为 false**：超时只说明通信或执行有问题。

## 常见错误及原因

- `VALIDATION_ERROR`：任务不存在

## 权限要求

`task.read`

## 业务风险

low：只读。误用此结果作为"完成依据"属于流程错误，接口已在响应中显式声明

## 相关契约

`backend/src/factoryflow/capabilities/contracts.py` 中 `CAP-TASK-012`。
