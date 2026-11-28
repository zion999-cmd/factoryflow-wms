# 工程状态（Status）

> 本文件是当前工程事实的唯一汇总入口。更新时间以最后一次提交为准。

## 项目概览

- 项目：FactoryFlow WMS
- 仓库：`zion999-cmd/factoryflow-wms`（Private）
- 当前阶段：P0000 工程初始化与治理基线
- 技术栈：未确定
- 开源许可证：未添加（待决策）

## 任务状态

| 任务 | 标题 | 状态 | 验证 | 说明 |
|------|------|------|------|------|
| P0000 | 项目初始化与工程治理基线 | DONE | PASS | 见 `docs/handoffs/P0000.md` |
| P0001 | Open-source WMS Due Diligence | PROPOSED | NOT_APPLICABLE | 未授权，不得自动进入 |
| P0002 | Hikrobot RCS Protocol & Mock | PROPOSED | NOT_APPLICABLE | 未授权 |
| P0003 | WMS Domain Fit & Selection Decision | PROPOSED | NOT_APPLICABLE | 未授权 |
| P0004 | Warehouse Minimal Vertical Slice | PROPOSED | NOT_APPLICABLE | 未授权 |

## 状态与验证术语

- 任务状态：`PROPOSED` / `TODO` / `DOING` / `BLOCKED` / `DONE` / `REVIEWED` / `REWORK`
- 验证结果：`PASS` / `FAIL` / `NOT_TESTED` / `NOT_APPLICABLE`
- `DONE` ≠ `PASS`；`DONE` 不代表已通过审核。

## 待决策事项

- 技术栈（语言/运行时/依赖管理/数据库/测试框架/CI）
- WMS 底座：二开 vs 自研 Kernel（P0003）
- 开源许可证与商业化策略
- MES 接口契约（待接口文档取得后）
