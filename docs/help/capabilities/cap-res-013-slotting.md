# CAP-RES-013 / CAP-RES-015 · 上架推荐与评分

查询契约 2.0.0，独立写入契约 1.0.0。

在「策略与优化 → 上架策略」选择仓库、货主或物料。013 v2 只允许 get_config、recommend。
选择实物身份时按本仓正余额校验物料、货主、单位与批次。旧仓级记录保留只读。实际评分按仓库和货主读取。
修改时使用 015 v1 的 set_config，提供明确仓库、货主及 expected_version（首次 0）。只改指定的权重或启停状态。
停用保留版本，恢复后沿用权重。版本冲突请重读当前策略。推荐结果不构成授权或实际作业凭据。

查询需 stock.read。正式写入另需 strategy.manage 与本人操作，使用命令信封 command_ref。CLI 的 preview 不能改策略。
旧写请求会被拒绝，先检查原结果再切换至新接口。结果未知时先查原命令。委托代理及助手只能执行列明的只读查询。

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
