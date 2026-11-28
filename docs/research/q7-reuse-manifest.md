# Q7 Simple WMS 代码复用清单（Reuse Manifest）

> 来源：`https://github.com/q7-technology/simple-wms`，MIT License，Copyright 2026 Q7 Technology
> 固定 Commit：`d0b1cbe76ea5dc1ba0ebb68ac444522263cd075f`
> 分类：**原样复用**（直接复用，保留版权）/ **改造复用**（基于其改造，需修改说明）/ **设计参考**（只借鉴设计，不复制源码）/ **不采用**
> FactoryFlow 自身许可证另行决定；复用代码保留 MIT 声明。

## 1. 逐模块分类

| Q7 模块 | 路径 | 分类 | 复用方式与修改说明 |
|---------|------|------|--------------------|
| 追加只读触发器 | `api/alembic/versions/0001_skeleton.py` | 原样复用 | 标准 SQL 模式；本基线在 `0001_initial` 迁移中实现等价触发器 |
| StockLedger / StockBalance 模型 | `api/wms/models/stock.py` | 改造复用 | 字段简化为厂商无关标识；保留追加流水 + 物化余额 + 唯一约束设计 |
| 统一过账 `post()` / `rebuild_balances()` | `api/wms/services/ledger.py` | 改造复用 | **修复并发首建余额竞态**（INSERT ON CONFLICT + 重锁）；命名改 FactoryFlow |
| 并发行锁模式 | 同上（`with_for_update`） | 原样复用 | 模式沿用 |
| 统一任务模型 | `api/wms/models/task.py` | 设计参考 | P0004 实现任务时参考「一切皆任务」+ 状态机字段 |
| 容器 / HU / SSCC | `api/wms/models/documents.py`（Container） | 设计参考 | P0004 实现 HU 时参考 pallet/carton/tote + 嵌套 |
| 生产发料（线边） | `api/wms/models/documents.py`（ProductionOrder/Component.deliver_to_id） | 设计参考 | 参考「组件送达线边库位」语义 |
| 事件封套 / 幂等 | `api/wms/models/integration.py` + `services/events.py` | 设计参考 | 参考 `message_id` 幂等 + 签名/排队/重试；本基线暂不实现出站 |
| SAP 适配器示例 | `api/wms/services/sap.py` | 设计参考 | 参考「Adapter 不触碰核心」的隔离方式 |
| 配置 / db 模式 | `api/wms/config.py` / `db.py` | 改造复用 | 改为 FactoryFlow 命名与 `FFWMS_*` 环境变量 |
| REST 路由 | `api/wms/api/routes/*` | 设计参考 | 本基线仅 /health + 只读库存查询 |
| 前端（React/Vite/Scanner PWA） | `apps/*` | 不采用 | FactoryFlow 前端另起（P0004 及以后） |
| 打印 / Platen | `services/printing.py` | 不采用 | 本阶段不涉及 |
| OIDC/SSO | `services/sso.py` | 不采用 | 本阶段不涉及 |
| demo 数据 | `wms/demo.py` | 不采用 | 用测试 fixture 替代 |

## 2. InvenTree 设计参考点（不复制源码）

| 参考点 | 位置 | 用途 |
|--------|------|------|
| 行锁并发 `lock_quantity` | `stock/models.py` | 并发扣减模式（已吸收进本基线过账服务） |
| 库存历史/审计 | `stock/status_codes.py` + `audit/` | 追踪事件码与审计链设计 |
| 插件框架 | `plugin/_internal/registry.py` | Plugin 注册/契约设计参考 |
| 设备集成 Machine API | `machine/` | RCS Adapter 落点设计参考 |
| 转运单 TransferOrder | `order/` | 移库/转运任务设计参考 |

## 3. 许可与溯源要求

- 任何「原样复用 / 改造复用」的代码须在文件头或注释保留来源与 MIT 声明。
- 本基线 `backend/` 代码若直接复用 Q7 片段，逐处标注 `Derived from Q7 Simple WMS (MIT, commit d0b1cbe)`。
- FactoryFlow 自身许可证待 D 决策；在决策前仓库保持现有 Public 状态且不添加产品开源许可证。

## 4. 边界

- 本清单仅覆盖 P0003 工程基线范围；P0004 及后续再扩编（任务、HU、出站事件等）。
- 未纳入本基线而复用的 Q7 代码，均按「设计参考」处理，不复制源码。
