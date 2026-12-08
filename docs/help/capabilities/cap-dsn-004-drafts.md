# CAP-DSN-004 — 画布草稿与 DXF 底图（设计元数据）

**契约版本：** 1.0.0  **副作用级别：** write（设计元数据）  **权限：** `designer.read`

## 用途

保存/查看/丢弃画布草稿与 DXF 底图：图层显隐、标定比例、区域描绘、模板预设。

## 动作

`save`、`list`、`get`、`discard`、`save_background`、`list_backgrounds`。

## 规则

- 草稿与底图存放在 `design_draft` / `design_background`，**不是**仓库模型的一部分：
  任何业务读（库存、容量、可用量、候选、推荐）都不会读取它们。
- 已应用（`status=applied`）的设计不可 `discard`：其资源已是业务事实，只能按配置变更流程处理。
- 设计元数据本身不产生库存、不产生库位、不改变任何资源状态。
