# CAP-CFG-005 — 初始化模板与配置检查（只读）

**契约版本：** 1.0.0  **副作用级别：** read  **权限：** `masterdata.read`

## 用途

新建仓库时的结构起点与上线前检查：模板给出**功能区候选**（储存、拣选、收货暂存、发运暂存、线边），检查给出可追溯的阻断/警告/未知/通过清单。

## 输入

| 字段 | 说明 |
|---|---|
| `action` | `list_templates` / `preview` / `check` |
| `template_code` | `flat-warehouse` / `rack-warehouse` / `manufacturing-support` / `process-plant` / `discrete-plant` / `mixed-warehouse` |
| `warehouse_id` / `owner_id` | 真实仓库与货主 |
| `area_codes` | 选择要创建的功能区 |

## 实施档案

在「配置中心」选择工厂及运行模式，进入初始化向导，先在顶部核对仓库。选择结构模板后可分开预览功能区和仓库实施档案。档案中选择独立运行、企业集成或自动化协同，并核对设计器条码格式。填写理由，查看编码示例、影响数量和不兼容项。若不同仓库有同名库位，建议选带仓库标识。确认前先核实客户现有设备能否读取及标签尺寸。

`preview` 可携带 `profile`，包含 `mode`（standalone、integrated 或 automation）、`encoding`（raw 或 warehouse）、`reason`、`expected_version`。仅设置档案须明确传空数组 `area_codes=[]`，省略该字段表示选中所有功能区。预览的 `inputs.profile` 包含发布前后选项和库位兼容性。若有冲突先处理再预览。

`check` 返回 `profile` 当前版本和 `profile_history` 发布记录。历史支持 `offset`、`limit` 和 `more`。版本 0 表示未发布。运行模式供实施核查，连接器、设备、授予权限和责任边界须独立核实。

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
