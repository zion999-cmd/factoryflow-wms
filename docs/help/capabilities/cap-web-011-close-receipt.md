# CAP-WEB-011 — 结束本批收货或正常关闭

**契约版本：** 1.0.0  **副作用级别：** write  **权限：** `inbound.receive`

## 用途

存在未决差异时先处理。足量时正常关闭，分批到货可保留缺口。最终短收须走[短收审批](receipt-short.md)。

## 输入

| 字段 | 说明 |
|---|---|
| `receipt_id` | 收货单 |
| `allow_short` | 兼容字段，不授予短收权 |
| `finish_batch` | 实收后仅结束本批，保留未满足需求 |
| `note` | 关闭说明 |

## 输出

`{receipt_id,state,closed_at}`。

## 规则

- 短收按**需求行**计算，不是按本收货单私有的期望数量。
- 关闭只改变单据状态；已过账库存不变。

## 相关

- 页面—能力映射：`docs/product/p0006.3-console-capability-map.md`
- 统一提交生命周期：`web/src/api/submission.ts`
