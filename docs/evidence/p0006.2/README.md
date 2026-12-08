# P0006.2 产品验收证据（Warehouse Designer）

真实 FastAPI + PostgreSQL + 浏览器。所有断言读取服务端业务事实，不以画布或 JSON 回显作为证据。

## 1. 运行方式

```bash
bash web/e2e/prepare-db.sh                                  # 全新库 + 迁移 0043 + bootstrap
cd web && FFWMS_EVIDENCE=p0006.2 npx playwright test e2e/designer.spec.ts   # A–J
cd web && FFWMS_EVIDENCE=p0006.2 npx playwright test e2e/web-console.spec.ts # P0006.1 回归
```

- 后端：`FFWMS_DATABASE_URL=...factoryflow_e2e FFWMS_AUTH=database FFWMS_WEB_DIST=../web/dist`。
- 库存通过 `web/e2e/seed-designer-stock.sh` → `tools/wms-ops/seed_location_stock.py` 走真实
  Core 服务（建单 → 收货 → 上架 → 过账）进入 Designer 生成的库位。
- 助手脚本：`tools/wms-ops/make_dxf_sample.py`（合成 DXF）、`decode_label.py`（zxing-cpp 解码）、
  `occupancy_total.py`（经 `designer_service.occupancy` 统计）。

## 2. 截图

| 文件 | 场景 | 内容 |
|---|---|---|
| `01-preview-2400.png` | A | 2400 库位参数 + 服务端预览通过（可应用） |
| `02-canvas-2400.png` | A | 画布渲染真实库位网格（含库区边界） |
| `03-floor-stack.png` | B | 地堆区域与双层堆叠 |
| `04-excel.png` | C | Excel 模板/导出/导入面板 |
| `05-cad.png` | D | DXF 底图与图层 |
| `06-conflicts.png` | E | 冲突列表（重复编码/空间重叠） |
| `07-occupancy.png` | F | 运营模式：真实占用 |
| `08-permissions.png` | H | 权限与作用域 |
| `09-labels.png` | I | 批量库位标签（Code 128） |
| `10-workspace.png` | J | 结构树 + 画布 + 属性面板 |

## 3. 事实断言摘要

| 场景 | 断言（服务端事实） |
|---|---|
| A | `CAP-DSN-001` 返回 locations=**2400**、aisles=**10**、racks=**200**、levels=[1,2,3,4]；编码唯一；坐标/容量非空 |
| B | 地堆库位均有 `StorageStack.max_layers=2` 且含两层 `StackPosition`；坐标在绘制边界内 |
| C | 导出为真实 xlsx；非法行（未知库区）→ 409/422 且**零写入**；合法行按 code 更新成功 |
| D | DXF 单位 mm、`metres_per_unit=0.001`、图层 `AREAS/WALLS`、包围盒 20 m；生成库位 x≥60 与校准一致 |
| E | 重复设计 → `duplicate_code` 冲突且应用被拒；地堆与既有足迹重叠 → `space_conflict`；批量编辑未知编码 → 不可应用 |
| F | 有库存的库位仍 `occupied=true` 且数量>0；复用其编码的设计被判定冲突 |
| G | `CAP-RES-009` 候选包含 Designer 库位；占用统计 >0（经产品读路径） |
| H | 越权仓库的 `CAP-DSN-001` 被拒绝（4xx） |
| I | 标签 `code128`，`zxing-cpp` 解码结果 = 库位编码 |
| J | 结构树含真实计数、画布可交互、批量面板为参数表单且预览按钮存在 |

## 4. 后端专项证据

`backend/tests/test_p00062_designer.py`（19 项）覆盖：层级生成、2400 规模、重复编码冲突、
失败零写入、地堆双层真实堆叠、通道排除、多层承重必填、预览不写库、Excel 往返与错误行、
DXF 解析（含非法输入）、占用与未知容量、标签与未知编码拒绝、越权拒绝、批量编辑白名单、
区域复制只带配置、已应用草稿不可丢弃。

## 5. 性能实测（本机）

| 操作 | 规模 | 耗时 |
|---|---|---|
| 应用参数化生成 | 2400 库位 | 约 1–2 s（含 10 巷道 / 200 货架 / 800 层位） |
| 结构读取 | 2000 行 | 约 0.2 s（0.9 MB 响应） |
| 占用读取 | 2000 行 | 约 0.35 s（1.3 MB 响应） |
| 画布渲染 | 2400 矩形（单 Canvas） | 浏览器首屏同量级 |

## 6. 限制

- 单层画布：超过 2000 行需按库区/层位收窄（验收规模 2400 已可查看，但一次渲染上限受浏览器影响）。
- DXF 仅支持二维有限实体，不解析 DWG、不执行文件内容；不做自动语义识别。
- 区域复制只复制配置，不复制库存/任务/冻结事实。
- 已应用设计不可"撤销"：只能通过配置变更处理（不建通用版本控制）。
