# P0005-A 检查点（会话未完成，按 §5 持久化）

> 基线 `f7caa4506661ef455eb50be87178e60411ad768a`。**A 包未完成**，本文件只保存已核对事实与续作入口。

## 一、本会话已完成

1. `docs/status.md` 状态同步：P0004.3 及 A～D = REVIEWED/PASS；`STANDARD` **49/75**（65.3%）；
   backend **527**；contract **83**；契约 **45**；场景目录口径 **15/19**（业务场景 15/18，S-13 独立）。
   `make docs-check` 通过（C1–C23）。

## 二、已核对事实（可直接复用的证据）

### 2.1 能力矩阵现状（脚本解析 `wms-capability-coverage.md`，非手工累加）

`STANDARD` 75 = **49 IMPLEMENTED / 17 PARTIAL / 9 DESIGNED**。

非 IMPLEMENTED 清单（含缺口归因，来自 P0004.3-D 复核）：

| 能力 | 状态 | 缺口 |
|------|------|------|
| CAP-RES-005/006/007 | PARTIAL | 堆叠模型在、无层数/承重/重排算法 |
| CAP-RES-004、CAP-HU-005 | PARTIAL/DESIGNED | Carrier 仅可空外键；无非标载具类型 |
| CAP-RES-001/002 | PARTIAL | 容量按总量，无体积/重量；无巷道层级 |
| CAP-MD-001/002/006 | PARTIAL | 无序列号逐件管控、无巷道层级 |
| CAP-TASK-002/005 | PARTIAL | 无接管升级策略、S-09 取证流程 |
| CAP-AUD-003/004 | PARTIAL | 无全局审计检索/统一追溯视图 |
| CAP-IN-004 | PARTIAL | 待检→可用转换未场景化验收 |
| CAP-INV-001/008 | PARTIAL | 单据来源字段、在途双计守卫边界 |
| CAP-HU-002 | PARTIAL | `hu_type` 为自由文本，**无 mixing_policy 校验** |
| CAP-RES-003 | DESIGNED | 站点/工作站解耦 |
| CAP-INV-011/012 | DESIGNED | TaskTransit 核心已实现，全量对账/PositionMismatch 记录未做 |
| CAP-IE-001/002/003/004/005 | DESIGNED | 补货、冻结/解冻策略、质量转换编排、重排任务、在途回源编排 |

### 2.2 证据索引（域 → 代码/测试）

| 域 | 源码 | 测试 |
|----|------|------|
| 主数据/资源 | `domain/masterdata.py`、`services/masterdata_service.py` | `test_domain_foundation/hardening` |
| 库存身份/余额/流水 | `domain/models.py`、`domain/posting.py` | `test_posting.py`、`test_consistency.py` |
| 预占/冻结 | `domain/reservation.py`、`services/reservation_service.py` | `test_domain_hardening`、`test_concurrency.py` |
| HU | `domain/hu.py`、`services/hu_service.py` | `test_putaway_tasks.py`、`test_acceptance_d.py` |
| 入库 | `domain/inbound.py`、`services/inbound_service.py` | `test_inbound_receiving/properties/capabilities.py` |
| 任务/上架 | `domain/task.py`、`services/task_service.py` | `test_putaway_tasks.py`、`test_task_capabilities.py` |
| 移库/在途 | `domain/transfer.py`、`services/transfer_service.py` | `test_transfer_transit.py` |
| 出库 | `domain/outbound.py`、`services/outbound_service.py` | `test_outbound.py` |
| 盘点 | `domain/counting.py`、`services/count_service.py` | `test_counting.py` |
| 逆向 | `domain/returns.py`、`services/return_service.py` | `test_returns.py` |
| 契约 | `capabilities/{contracts,client,approval}.py`（45 个） | `test_task_capabilities.py`、`make capabilities` |

## 三、未完成（续作入口）

- `docs/product/standard-wms-capability-gap.md`：75 项逐项审计表（ID/状态/含义/证据/缺口/F 域/依赖）
  + 新增候选能力登记（HUType、Carrier、PackingUnit、随机堆叠、补货、策略、Web/PDA、AI Copilot 的 CAP 覆盖复核）。
- `docs/product/standard-wms-feature-catalog.md`：F01～F20。
- `docs/handoffs/P0005-A.md`：A 包正式 Handoff（本文件为检查点，不替代）。

**续作第一步**：以 §2.1 清单为骨架生成 75 行审计表（脚本从矩阵导出 ID/状态，人工补证据与 F 域映射），
再落地 F01–F20 目录，最后写 Handoff 并跑 `make docs-check`。

## 四、文件与提交状态

- 本会话修改：`docs/status.md`（同步）、新增本检查点文件。
- 未创建 `docs/product/**`，未写任何 A 包正式交付物，未触碰代码/迁移/契约。
