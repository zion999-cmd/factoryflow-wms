# Third-Party Notices

FactoryFlow WMS contains code derived from third-party open-source projects.
This file records what was used, under which licence, and where it lives.

The authoritative reuse analysis is `docs/research/wms-reuse-gap-matrix.md`,
`docs/research/wms-reuse-decisions.md` and `docs/research/wms-reuse-provenance.md`.

---

## Q7 Simple WMS

- **Source**: https://github.com/q7-technology/simple-wms
- **Fixed commit**: `d0b1cbe76ea5dc1ba0ebb68ac444522263cd075f`
- **Licence**: MIT
- **Copyright**: Copyright (c) 2026 Q7 Technology

### Where it is used

| FactoryFlow file | Q7 source | Nature |
|------------------|-----------|--------|
| `backend/src/factoryflow/domain/posting.py` | `api/wms/services/ledger.py` | Adapted: unified posting, idempotent command, row-locked balance update, `rebuild_balances` |
| `backend/alembic/versions/0001_initial.py` | `api/wms/alembic/versions/0001_skeleton.py` | Copied: the `block_change()` trigger + append-only `stock_ledger` guard |
| `backend/src/factoryflow/domain/models.py` | `api/wms/models/stock.py` | Adapted: ledger/balance shape, then extended for `InventoryIdentity` (D0007) |
| `backend/src/factoryflow/services/hu_service.py` | `api/wms/services/containers.py` | Adapted: `CAN_HOLD` matrix, nesting with cycle detection, family move, content-from-ledger |
| `backend/src/factoryflow/services/masterdata_service.py` | `api/wms/models/structure.py` | Adapted: site/warehouse/zone/location vocabulary, `Zone.kind`, `Location.access/mixing/capacity` |
| `backend/src/factoryflow/services/reservation_service.py` | `api/wms/services/reservations.py` | Adapted: rebuild-from-open-records, FEFO→FIFO ordering, `with_for_update` |
| `backend/src/factoryflow/domain/inbound.py` | `api/wms/models/documents.py` (`Receipt`/`ReceiptLine`) | Adapted: document shape, cumulative received quantity, receipt lifecycle vocabulary; extended with `ReceiptVariance`, `ReceiptHuAllocation`, `PutawayDemand` (P0004.2-A) |
| `backend/src/factoryflow/services/inbound_service.py` | `api/wms/services/tasks.py` (`_confirm_receive`) | Adapted: mandatory receiving location, batch match/tracking rules, mixing check, over-tolerance needs authority, cumulative quantity, event emission (P0004.2-A) |
| `backend/src/factoryflow/domain/task.py` | `api/wms/models/documents.py` (`Task`/`TaskLine`) | Adapted: task/line shape and cumulative confirmation; extended with separate suggested/actual locations and explicit confirmed/posted timestamps (P0004.2-B) |
| `backend/src/factoryflow/services/task_service.py` | `api/wms/services/tasks.py` (`_confirm_putaway`) | Adapted: mandatory destination, capacity and mixing checks; confirmation deliberately does not post (P0004.2-B) |
| `backend/src/factoryflow/services/transfer_service.py` | `api/wms/services/transfers.py`, `api/wms/services/reservations.py` | Adapted: two-leg cross-warehouse transfer through a real in-transit bucket; reservations relocated with the stock (P0004.2-C) |

### What was deliberately **not** taken

- `max(0, reserved - qty)` release clamping (loses newer reservations) — replaced by idempotent, state-guarded release.
- Zero-then-rebuild of `reserved` — replaced by advisory-locked, per-key absolute assignment.
- Container codes as free-text content keys — replaced by `hu_id` foreign keys.
- `actor.supervisor` self-asserted permission for over-tolerance receipts — replaced by a server-verified `ApprovalGrant` (P0004.2-A).
- `receipt_tolerance_pct` configurable tolerance — not ported; the packaged rule is "beyond the demand remainder is a variance" (recorded as a follow-up).
- Q7's "confirm the task and post in one step" — split into confirm (field fact) and post (stock fact) so the two can be audited separately.
- The React/Vite/Scanner frontend, printing, SSO, and the demo seed data.

---

## InvenTree

- **Source**: https://github.com/inventree/InvenTree
- **Fixed commit**: `4ec57581ea4e63932299dbb47b314974c915c3c4`
- **Licence**: MIT
- **Copyright**: Copyright (c) 2017 - InvenTree Developers

### Where it is used

No InvenTree source code has been copied. The following **designs** were reused
and re-implemented against the FactoryFlow/SQLAlchemy stack:

| Design | InvenTree reference | Re-implementation |
|--------|--------------------|-------------------|
| Conditional serial uniqueness + lock-before-create | `stock/models.py:514-529`, `_lock_serial_numbers()` | `serial` unique constraint + `ON CONFLICT DO NOTHING` + re-select |
| Computed (not stored) availability | `StockItem.unallocated_quantity` | `inventory_service.available()` (F08) |
| Multi-value quality status vocabulary | `stock/status_codes.py` | 4 gate values + `reason_code` detail (ADJ-2) |
| Owner entity with location inheritance | `users/models.py:Owner`, `get_location_owner()` | `owner` entity + product-owner fallback |

---

## Evaluated but not used

| Project | Licence | Reason |
|---------|---------|--------|
| GreaterWMS | Apache-2.0 (backend) + **AGPL-3.0** (frontend) | Counter-based stock, no ledger, no concurrency control; AGPL frontend carries copyleft risk |
| ModernWMS | Apache-2.0 | Counter-based stock, no effective test suite, no concurrency versioning |

---

## FactoryFlow's own licence

**Not yet decided.** Until the project owner approves a licence, no product
licence file is added and the third-party notices above must be preserved.

## 前端依赖（P0006.1，`web/`）

| 组件/库 | 版本 | 许可证 | 用途 |
|---|---|---|---|
| react / react-dom | 18.x | MIT | UI 运行时 |
| antd | 5.x | MIT | 企业级组件库（表格/表单/弹窗/国际化） |
| @ant-design/icons | 5.x | MIT | 图标 |
| react-router-dom | 6.x | MIT | 路由 |
| dayjs | 1.x | MIT | 日期（AntD 同源） |
| vite | 6.x | MIT | 开发与构建 |
| typescript | 5.x | Apache-2.0 | 类型系统 |
| vitest / @testing-library/* | 2.x / 16.x | MIT | 单元与组件测试 |
| playwright / @playwright/test | 1.49.x | Apache-2.0 | 浏览器 E2E |
| openapi-typescript | 7.x | MIT | 由 OpenAPI 生成类型 |
| eslint 及插件 | 9.x / 8.x | MIT | 静态检查 |

完整依赖树与许可证以 `web/package-lock.json` 与各包 `LICENSE` 为准；均为宽松许可证，
未引入 GPL/AGPL 类传染性许可证。构建产物不包含第三方源码的修改版本。

## 前端（P0006.1 / P0006.2）

| 依赖 | 版本 | 许可证 | 用途 |
|---|---|---|---|
| react / react-dom | 18 | MIT | UI 运行时 |
| react-router-dom | 6 | MIT | 路由 |
| antd | 5 | MIT | 组件库 |
| vite | 6 | MIT | 构建 |
| typescript | 5 | Apache-2.0 | 类型 |
| **react-konva / konva** | 18 / 9 | **MIT** | Warehouse Designer 二维画布（P0006.2） |
| vitest / @testing-library/react | - | MIT | 单元/组件测试 |
| @playwright/test | - | Apache-2.0 | 浏览器验收 |

## 后端（P0006.2 新增）

| 依赖 | 版本 | 许可证 | 用途 |
|---|---|---|---|
| **ezdxf** | 1.4 | **MIT** | DXF 底图解析（只读有限二维实体） |
| **openpyxl** | 3.1 | **MIT** | Excel 模板/导出/导入 |
| **python-barcode** | 0.16 | **MIT** | Code 128 标签编码 |
| **zxing-cpp** | 3.2 | **Apache-2.0** | 条码标准解码（仅测试与标签验证工具） |
| **pillow** | 11 | **MIT**（HPND） | 条码验证时的图像处理 |
| **shapely** | 2.2 | **BSD-3-Clause** | Designer 多边形包含与 footprint 相交判定（P0006.2 整改） |

以上依赖均通过 `pip`/`npm` 安装，不复制其源码到本仓库核心；许可证允许商业使用与再分发，
保留其许可证声明义务由依赖包自身携带。
