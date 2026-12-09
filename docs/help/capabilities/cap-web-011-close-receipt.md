# CAP-WEB-011 — 关闭收货单（短收）

**契约版本：** 1.0.0  **副作用级别：** write  **权限：** `inbound.receive`

## 用途

关闭一张收货单，并先把剩余短收登记到需求行；未决差异必须先裁决。

## 输入

| 字段 | 说明 |
|---|---|
| `receipt_id` | 收货单 |
| `allow_short` | 是否允许短收（默认是） |
| `note` | 关闭说明 |

## 输出

`{receipt_id,state,closed_at}`。

## 规则

- 短收按**需求行**计算，不是按本收货单私有的期望数量。
- 关闭只改变单据状态；已过账库存不变。

## 相关

- 页面—能力映射：`docs/product/p0006.3-console-capability-map.md`
- 统一提交生命周期：`web/src/api/submission.ts`
