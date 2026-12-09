# Warehouse Designer 架构（P0006.2）

> 适用：`/app/designer` 工作台、`CAP-DSN-001..008`、`designer_service`。
> 设计原则：**单一仓储资源事实源**，设计器不建立第二套库位模型。

## 1. 分层

```
浏览器（React + react-konva）
  ├── pages/designer/DesignerPage.tsx    结构树 / 画布 / 属性面板 / 批量建模 / Excel / DXF / 标签
  ├── api/designer.ts                    只读走 invokeRead，写入走统一提交生命周期
  └── api/submission.ts                  写命令的稳定 command_ref + 未知结果查询
        │  HTTPS 同源
        ▼
FastAPI
  ├── CAP-DSN-001 结构读取（只读）        ├── CAP-DSN-005 Excel 交换（写）
  ├── CAP-DSN-002 设计预览（只读）        ├── CAP-DSN-006 DXF 解析（只读）
  ├── CAP-DSN-003 设计应用（写，事务）    ├── CAP-DSN-007 运营占用（只读）
  ├── CAP-DSN-004 草稿/底图（设计元数据） └── CAP-DSN-008 库位标签（只读）
        ▼
designer_service → 既有 masterdata / resource / space / stack 服务
        ▼
PostgreSQL（site/warehouse/zone/aisle/rack/location + storage_stack/position）
```

## 2. 单一事实源

| 概念 | 存放位置 | Designer 的角色 |
|---|---|---|
| 区域 | `zone`（含 `boundary`、`x_m/y_m`） | 应用时创建/复用，预览**不写** |
| 巷道 / 货架 / 层位 | `aisle`、`rack`、`location.level_no` | 应用时创建；货架足迹由库位坐标包围盒体现 |
| 库位 | `location`（坐标、尺寸、容量、承重、混放、可达性） | 应用时创建并按真实规则校验 |
| 堆叠 | `storage_stack`、`stack_position` | 地堆多层时创建真实层位 |
| 设计草稿 / DXF 底图 | `design_draft`、`design_background` | 仅工作物料，业务读**永不**引用；写入属 `CAP-DSN-009` |

因此不存在"设计器库位 → 业务库位"的映射表：画布上的每个图元就是一个 `location` 行。

## 3. 预览与应用

```
参数 / 画布 → CAP-DSN-002 预览（只读：计划 + 计数 + 冲突）
                    │ applicable = 无冲突
                    ▼
          CAP-DSN-003 应用（单事务，重新校验，command_ref 幂等）
                    ├─ 冲突 → 整批拒绝（不留下半套仓库）
                    └─ 成功 → 真实资源 + 审计 designer.applied
```

- **预览不写库**：`plan_*` 只读数据库；zone/boundary 在应用时才创建（有测试守护）。
- **重新校验**：应用时按最新事实重算计划，期间的变化导致拒绝。
- **幂等**：同一 `command_ref` + 相同 payload 由能力层重放；已存在编码按复用计 `reused`。
- **冲突类型**：`duplicate_code`、`duplicate_aisle`、`duplicate_rack`、`space_conflict`、
  `unknown_parent`、`invalid_capacity`、`invalid_weight`、`empty_area`。

## 4. 参数化生成

- **货架网格**：巷道 × 货架 × 层 × 位；编码模板按 `{zone}/{aisle}/{rack}/{level}/{slot}`
  展开（默认含库区前缀，避免同仓区块编码冲突）；层是**垂直**属性，同层共享货架足迹，
  画布一次只画一个层位（层位选择器 + 结构树展开）。
- **地堆区域**：矩形边界内按托盘占地布点，支持通道（`lanes`）排除、越界检查、
  与既有库位足迹重叠检查、`max_layers` + 承重生成真实堆叠层位。
- **上限**：单次 20000 库位（2400 是验收规模，不是产品上限）。

## 5. Excel 交换

| 动作 | 说明 |
|---|---|
| `template` | 真实 xlsx（表头 + 示例行） |
| `export` | 导出仓库/库区配置，可编辑后再导入 |
| `import_preview` | 逐行校验，返回新增/更新与带行号的阻断性错误 |
| `import_apply` | 整批原子应用 |

- 以 `code` 识别对象；可维护字段白名单固定（编码/库存/任务状态不可导入）。
- 存在阻断性错误 → 整批零写入。
- 写入走 `masterdata_service` / `resource_service`，不直接改列。

## 6. DXF 辅助

`ezdxf` 解析 → 归一化二维几何（米）+ 图层 + 单位 + 包围盒 → 前端叠加显示与比例校准 →
操作员确认区域后套用生成模板。DXF 只是底图：**不会**自动成为业务资源。

## 7. 运营占用视图

同一空间模型，另一种呈现：库存数量、预占/冻结、HU、质量、堆叠层、容量使用率。全部来自
既有库存事实；**未知即未知**（未声明容量的库位 `capacity_usage_pct = null`）。受限主体必须
同时具备仓库与货主授权，不能通过颜色/计数/下钻看到他人库存。

## 8. 标签

`python-barcode` 生成 Code 128 SVG，编码值 = 库位编码；`zxing-cpp` 在测试与验证工具中作为
标准阅读器证明可扫描还原。不涉及打印驱动。

## 9. 与业务策略的关系

生成的空间与物理属性直接被 `CAP-RES-009`（合法候选）、`CAP-RES-013`（上架推荐）、
`CAP-RES-012`（距离/空间模型）、`CAP-RES-010`（堆叠可达性）、`CAP-RES-014`（重排）使用，
没有额外的转换层。Copilot 上下文（`web/src/copilot/context.ts`）可携带当前仓库/库区/
选中货架，供 P0006.5 复用。

## 10. 性能与边界

- 实测（本机，PostgreSQL）：2400 库位应用约 1–2 s；结构读取（2000 行）约 0.2 s；
  占用读取（2000 行）约 0.35 s；浏览器首屏画布渲染在同一量级（单 Canvas 节点）。
- 单画布 `konva` 场景图，不为每个库位创建 DOM 节点；超过 2000 行用分页/按库区收窄。
- 不做：三维数字孪生、通用 CAD 编辑、原生 DWG、AGV 路径规划、RCS 地图。

## 11. 交互完整性（整改后）

| 能力 | 实现 |
|---|---|
| 全仓访问 | `CAP-DSN-001` 服务端 `search` + `offset/limit`；界面三口径（全仓/筛选/已加载）+ 分页 |
| 定位 | 匹配结果列表（前 20）点击选中；画布按已加载库位包围盒自动适配 |
| 绘制 | 画布矩形/多边形，0.1 m 吸附；矩形拖拽或点击-移动-点击 |
| 选择 | 单选、Shift/⌘ 多选（画布与列表一致） |
| 批量 | 批量属性编辑（预览→应用）；区域复制（结构/属性/坐标/堆叠/边界） |
| 草稿 | 保存、列表、恢复、丢弃；预览撤销/重做/取消（跨页签保留） |

## 12. 空间校验（shapely）

| 规则 | 位置 |
|---|---|
| 槽位占地不超货架、方向决定朝向、层高/间距合法 | `plan_rack_grid` |
| 同层冲突（跨库区、含地堆）、同架多层共享足迹 | `_conflicts_with` |
| 真实多边形包含（L 形不填缺口）、通道/排除区、正步长、规划中限流 | `plan_floor_area` |
| 区域复制保留巷道/货架/层位（新编码 ≤32 字符） | `plan_duplicate_area` |
| 坐标更新与 Excel 空间更新复用同一约束 | `_apply_changes` / `plan_excel_import` |

## 12.1 事务与摘要（最终定点）

| 环节 | 规则 |
|---|---|
| 普通设计应用 | `plan_digest` 必填；锁 → `expire_all()` → 锁内重查权限/仓库 → 重算比对 → 写 fresh plan；已有库位不复用 |
| Excel 应用 | `excel_plan_digest`（仓库+行数据+新增+更新含 before+计数）；`CAP-DSN-003`/`005` 共用；无摘要拒绝；锁内重算比对 |
| 草稿标记 | 存在/仓库/作用域/状态/类型/payload 摘要全匹配，否则抛错并回滚整个应用 |
| 坐标变更 | 经 `space_service`，区域边界 + 同层冲突 + 占用保护，回读断言持久化值 |
| xlsx | 压缩包 16 MiB、解压后 100 MiB、20 000 行 |

## 12.2 占用口径

- **可见事实**（`visible:{occupied,not_occupied}`、`on_hand_by_uom`、`reserved_by_uom`、
  `held_by_uom`、`hu_codes`、`quality`、`visible_stack_layers_occupied`、
  `visible_capacity_usage_pct`）：一律按调用方授权货主过滤；全局主体选定货主时同样过滤。
- **物理事实**（`physical_known`、`occupied`/`free`、`physical_occupancy`、
  `capacity_usage_pct`、`stack_layers_occupied`）：仅当调用方能看见全部货主（全局且无货主筛选）
  时给出；否则 `physical_known=false`、`free=null`、`occupancy_known=false`，
  且 `physical_occupancy` 恒为 `unknown`、`capacity_usage_pct` 与 `stack_layers_occupied` 全文 `null`。
- 物理不可知时**不对任何行**给出层数差异，避免"有值/null"成为他人占用的推断信道；
  授权范围内层数以独立字段返回。
- 冻结只聚合授权货主的 `StockHoldAllocation`；范围聚合在 SQL 中完成，不使用页面行数推算。

## 13. 应用绑定、保护与撤回

```
预览（只读）→ plan_digest
        ↓ 应用：作用域锁 → 从请求重算 → 摘要比对 → 空间/物理重校验 → 单事务写入
        ↓ 失败：整批拒绝（无半套仓库）
撤回（CAP-DSN-009 withdraw）：空闲 → 停用（保留身份）/ 从未使用 → 删除；有业务引用 → 整批拒绝
```

保护规则（`_assert_change_is_safe`）：容量 ≥ 在手、承重 ≥ 实际载荷（未知即拒绝）、
尺寸 ≥ 现有 HU、占用中不得改存储模式/混放/坐标/层位/停用。

## 14. 契约副作用分类（整改后）

| 契约 | 权限 | 副作用 |
|---|---|---|
| `CAP-DSN-001/002/004/006/007/008` | `designer.read` | 只读（`effects=[]`） |
| `CAP-DSN-003/005` | `designer.write` | `write:masterdata` |
| `CAP-DSN-009` | `designer.write` | `write:masterdata`（草稿/底图/撤回） |
