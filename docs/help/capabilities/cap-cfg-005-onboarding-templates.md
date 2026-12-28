# CAP-CFG-005 — 初始化模板与配置检查（只读）

**契约版本：** 1.0.0  **副作用级别：** read  **权限：** `masterdata.read`

## 用途

新建仓库时的结构起点与上线前检查：模板给出**功能区候选**（储存、拣选、收货暂存、发运暂存、线边），检查给出可追溯的阻断/警告/未知/通过清单。

## 输入

| 字段 | 说明 |
|---|---|
| `action` | `list_templates` / `preview` / `check` |
| `template_code` | `flat-warehouse` / `rack-warehouse` / `manufacturing-support` |
| `warehouse_id` / `owner_id` | 真实仓库与货主 |
| `area_codes` | 选择要创建的功能区 |

## 输出

- `preview`：`{template,warehouse,objects,conflicts,digest,inputs}`
- `check`：`{warehouse,checks,summary:{blockers,warnings,unknown,ready}}`

## 规则

- 模板只产生**库区**，不产生货架、容量、库存或任何虚构业务数据；库位仍由仓库设计器绘制。
- 已存在同名库区且类型不一致 → `conflict`，不覆盖客户配置。
- 检查项区分 `pass/warning/unknown/not_applicable/blocker`；有阻断时 `ready=false`，不得伪称可运营。
- 物理事实未知时显示 `unknown`，不填 0。

## 相关

- 应用模板：`CAP-CFG-006`；绘制库位：`CAP-DSN-*`

检查时选择仓库和货主。岗位不足请核对启用状态、可登录性、本仓与货主授权、完整动作权限及申请和审批分离。检查通过仍须完成现场和切换验证。
