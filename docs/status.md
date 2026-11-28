# 工程状态（Status）

> 本文件是当前工程事实的唯一汇总入口。更新时间以最后一次提交为准。

## 项目概览

- 项目：FactoryFlow WMS
- 仓库：`zion999-cmd/factoryflow-wms`（Public，见 D0003）
- 当前阶段：P0001 已完成（候选 WMS 工程验证与证据采集），等待 ChatGPT 审核形成选型意见
- 技术栈：未确定
- 开源许可证：未添加（待决策）

## 任务状态

| 任务 | 标题 | 状态 | 验证 | 说明 |
|------|------|------|------|------|
| P0000 | 项目初始化与工程治理基线 | DONE | PASS | 见 `docs/handoffs/P0000.md` |
| P0001 | 开源 WMS 候选工程验证与证据采集 | DONE | PASS | 见 `docs/handoffs/P0001.md`（InvenTree 运行时 BLOCKED，见证据文档） |
| P0002 | Hikrobot RCS Protocol & Mock | PROPOSED | NOT_APPLICABLE | 未授权 |
| P0003 | WMS Domain Fit & Selection Decision | PROPOSED | NOT_APPLICABLE | 未授权，等待 ChatGPT 审核证据 |
| P0004 | Warehouse Minimal Vertical Slice | PROPOSED | NOT_APPLICABLE | 未授权 |

## 状态与验证术语

- 任务状态：`PROPOSED` / `TODO` / `DOING` / `BLOCKED` / `DONE` / `REVIEWED` / `REWORK`
- 验证结果：`PASS` / `FAIL` / `NOT_TESTED` / `NOT_APPLICABLE`
- `DONE` ≠ `PASS`；`DONE` 不代表已通过审核。

## 待决策事项

- WMS 底座：二开 GreaterWMS / 二开 InvenTree / 自研 Kernel（P0003，等待 ChatGPT 审核证据后决定）
- 技术栈（语言/运行时/依赖管理/数据库/测试框架/CI）
- 开源许可证与商业化策略（注意 GreaterWMS 前端 AGPL-3.0 的传染风险，见证据文档）
- MES 接口契约（待接口文档取得后）
