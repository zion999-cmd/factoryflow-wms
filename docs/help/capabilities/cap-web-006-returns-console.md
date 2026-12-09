# CAP-WEB-006 — 逆向单据工作台（只读）

**契约版本：** 1.0.0  **副作用级别：** read  **权限：** `return.read`

## 用途

逆向页的数据源：客户退货单（关联真实发运）与反向单据（供应商退货、报废）。

## 输入

| 字段 | 说明 |
|---|---|
| `warehouse_id` / `owner_id` | 可选收窄 |
| `kind` | 反向单据类型（`supplier_return/scrap`） |
| `search` | 单号或客户参考 |

## 输出

`returns{total,rows}`、`reverse_documents{total,rows}`。

## 规则

- 只读。
- 退货必须可追溯到发运（`shipment_id`）；报废与供应商退货是**审批后的负向过账**，本契约不显示未发生的过账。

## 相关

- 页面—能力映射：`docs/product/p0006.3-console-capability-map.md`
- 统一提交生命周期：`web/src/api/submission.ts`
