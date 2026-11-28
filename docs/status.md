# 工程状态（Status）

> 本文件是当前工程事实的唯一汇总入口。更新时间以最后一次提交为准。

## 项目概览

- 项目：FactoryFlow WMS
- 仓库：`zion999-cmd/factoryflow-wms`（Public，见 D0003）
- 架构形态：Standard WMS Core + Business Plugins + Integration Adapters（D0004）
- 当前阶段：P0001.1 已完成（核心复用验证与架构决策落地），等待 ChatGPT 审核选型意见
- 技术栈：未确定
- 数据库环境：复用既有 PostgreSQL 16（localhost:5433），专用库 `factoryflow_q7_test` / `factoryflow_inventree_test`
- 开源许可证：未添加（待决策）

## 任务状态

| 任务 | 标题 | 状态 | 验证 | 说明 |
|------|------|------|------|------|
| P0000 | 项目初始化与工程治理基线 | DONE | PASS | 见 `docs/handoffs/P0000.md` |
| P0001 | 开源 WMS 候选工程验证与证据采集 | REVIEWED | PASS | 见 `docs/handoffs/P0001.md`；InvenTree 运行验证由 P0001.1 补充 |
| P0001.1 | WMS 核心复用验证与架构决策落地 | DONE | PASS | 见 `docs/handoffs/P0001.1.md` |
| P0002 | Hikrobot RCS Protocol & Mock | PROPOSED | NOT_APPLICABLE | 未授权 |
| P0003 | WMS Domain Fit & Selection Decision | PROPOSED | NOT_APPLICABLE | 未授权，等待 ChatGPT 审核证据 |
| P0004 | Warehouse Minimal Vertical Slice | PROPOSED | NOT_APPLICABLE | 未授权 |

## 状态与验证术语

- 任务状态：`PROPOSED` / `TODO` / `DOING` / `BLOCKED` / `DONE` / `REVIEWED` / `REWORK`
- 验证结果：`PASS` / `FAIL` / `NOT_TESTED` / `NOT_APPLICABLE`
- `DONE` ≠ `PASS`；`DONE` 不代表已通过审核。

## 待决策事项

- WMS 底座：二开 Q7 Simple WMS / 二开 InvenTree / 自研 Kernel（P0003，等待 ChatGPT 审核 P0001/P0001.1 证据）
- 技术栈（语言/运行时/依赖管理/数据库/测试框架/CI）
- 开源许可证与商业化策略（Q7/InvenTree 均为 MIT；GreaterWMS 前端 AGPL-3.0 需规避）
- MES 接口契约（待接口文档取得后）
