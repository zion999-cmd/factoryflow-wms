# CAP-CFG-008 — 主数据批量导入预览（只读）

**契约版本：** 1.0.0  **副作用级别：** read  **权限：** `masterdata.write`

## 用途

把一份规整后的行数据（物料/伙伴/单位/分类）在**写入前**判定清楚：哪些新增、哪些更新、哪些冲突、哪些无效。

## 输入

| 字段 | 说明 |
|---|---|
| `dataset` | 物料 product、伙伴 partner、单位 uom、物料分类 category 或可维护的业务字典组代码 |
| `template` | 传 true 下载模板 |
| `rows` 或 `workbook` | 提交规整后的行或由服务端解析的单表 Excel 文件，最多 500 行，与模板下载互斥 |
| `owner_id` | 导入物料、伙伴工作簿时选择的货主 |

## 输出

`{dataset,rows:[{row,action,reason?}],summary:{create,update,conflict,invalid,total},digest}`

## 规则

- 单位与共享字典的导入预览还需全局配置权限。标准定义中的导出清单仅供核对，批量修改请下载导入模板。

- 预览的严格程度与写入一致：货主越权、分类不存在或已停用、伙伴缺少角色或货主关联都会让该行 `invalid`。
- 同文件内重复代码判 `invalid`，不猜测保留哪一行。
- 已存在的代码默认 `conflict`；显式 `update=true` 才按更新处理。
- 返回的 `digest` 是写入凭据。

## 相关

- 应用：`CAP-CFG-009`

### 工作簿入口

在 dataset 之外，rows、template=true、workbook 三选一。模板返回 workbook（Base64 的 xlsx），
工作簿预览按同一编码提交，物料与伙伴传授权 owner_id。预览返回 input_rows，
核对后原样作为应用时的 rows 并携带 digest。旧预览需要重新获取。
