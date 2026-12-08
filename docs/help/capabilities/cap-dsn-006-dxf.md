# CAP-DSN-006 — DXF 底图解析（只读）

**契约版本：** 1.0.0  **副作用级别：** read  **权限：** `designer.read`

## 用途

把 DXF 解析为**归一化二维几何**（米制），连同图层、单位与包围盒，供操作员标定比例、
在底图上描绘库区并套用生成模板。

## 输入

`warehouse_id`、`content_base64`（DXF）、可选 `unit_override`（mm/cm/m/in/ft/unitless）、
`scale`（单位换算倍数）、`name`、`save`（是否保存为底图）。

## 输出

`unit`、`unit_detected`（`$INSUNITS`）、`metres_per_unit`、`layers`（名称与实体数）、
`entities`（line / polyline / circle / arc / insert，坐标已换算为米）、`bounds`、`truncated`。

## 规则

- 使用 `ezdxf` 解析，**不自研解析器**；只读有限的二维实体类型，跳过不可读实体而非整体失败。
- 文件大小上限 8 MiB；不执行文件内的任何命令、脚本或外部引用（不加载 DWG、不调用外部程序）。
- DXF 是**底图**：不自动成为业务资源；必须由操作员确认区域并应用生成模板后，才产生真实库位。
- 真实工厂图纸不入库：仓库只允许脱敏或人工生成的示例。
