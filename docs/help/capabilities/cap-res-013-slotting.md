# CAP-RES-013 — 上架推荐与评分

**契约版本：** 1.0.0
**副作用级别：** read（`set_config` 为 write:masterdata）
**权限：** `stock.read`

所有操作均须选择仓库。推荐还需选择物料和货主。未选仓库时页面不查询或更新配置。

## 两阶段

1. **合法性**：完全复用 P0005.3 物理与业务约束（资源有效、存储模式、限制项、混放、
   容量/重量/体积/尺寸、堆叠可承载、可分配性）。**评分永远不能覆盖合法性**。
2. **评分**：可配置权重，确定性排序（同分按 `pick_sequence` 再按编码）。

## 评分项（默认权重）

`fixed_assignment`(30)、`same_product`(25)、`same_lot`(20)、`empty_location`(15)、
`abc_match`(20)、`distance`(25，仅使用**已声明类型**的距离)、`pick_sequence`(5)、
`utilization`(10)。

## 返回

候选列表含 `score`、`breakdown`、`explanation`；推荐项含位置与解释；无合法候选时
`reason=no_legal_candidate`。

## 规则

- 推荐**不改变库存**；正式执行仍重新校验物理约束与实际库存。
- ABC 匹配使用库位 `kind`（pickface/bulk/overflow）与分类提示，不做隐式推断。
