# CAP-RES-012 — 仓库空间模型与距离

**契约版本：** 1.0.0
**副作用级别：** write（`write:masterdata`；`model`/`distance`/`euclidean` 为只读动作）
**权限：** `masterdata.write`

## 动作

| `action` | 说明 |
|---|---|
| `create_layout` / `activate_layout` | 布局版本与当前生效版本 |
| `set_origin` | 仓库局部原点与朝向（度） |
| `set_coordinates` / `batch_coordinates` | 库位坐标（米），支持批量导入 |
| `set_zone_space` | 库区坐标与多边形边界 |
| `set_distance` | 端点间距离，**必须声明类型**（`travel` / `geometric`） |
| `distance` | 查询距离；未配置返回 `known=false`（`unknown`） |
| `euclidean` | 直线距离，返回时标注为 `geometric` |
| `model` | 该仓库空间模型 + **覆盖率**（有坐标的库位占比） |

## 规则

- **直线距离不得冒充搬运路径**：`geometric` 与 `travel` 分列，查询原样返回类型。
- 未配置距离即 `unknown`，不回退为直线估算；策略层会跳过未知距离。
- 坐标是既有 `Location`/`Zone`/`Workstation` 的附加属性，**不建立第二套位置账**。
- 无空间数据的仓库继续使用既有 `pick_sequence` 排序。

## P0008 工位测距

在库区路由与工位中选起点库位，按工位编码查找目的地。未知距离不要填零。核实行走或几何口径后登记米数（最多三位小数）与测量依据。仅维护本仓启用端点。修改已有工位距离时应提交 stations 返回的对应 distance 作为 expected_distance。发生冲突请重读，不覆盖其他人的修改。
