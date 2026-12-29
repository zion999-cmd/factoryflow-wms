# 配置与工厂初始化验证

2026-12-29，基于 e88f2a0，以下实测对应本目录首次提交。统一 DEV/TEST 的用法及回收要求见[操作说明](../../../../infra/local.md)。本批包含 0078，尚非阶段二全部交付。

## 并发及配置

1. `./wms test -vv --tb=short tests/test_p0009_configuration.py` 在 0077 复现，退出 1。事务 A 修改 v1 原因并持锁，观察连接用 pg_blocking_pids 确认 B 确实等待 A。A 提交后 B 按 v1 停用本应返回 stale，实际返回 retired。
2. 在 0078 的首次回归（下面命令不含最后的 action_receipts）68 过，1 失败，1 清理错误，退出 1。初始化回归会删除测试字典项再验证补种，外键使种子无法替换。改为独立保留原项身份、组、代码和版本的不可变快照，按原身份查询，重建同码不转移历史。清理失败是 ff_test 执行强制断开时权限不足。已在确认归属且零连接后用该账号回收当次临时库；夹具改为正常删除，其他会话存在即报错，不扩大授权。
3. `./wms test -vv --tb=short tests/test_p0009_configuration.py tests/test_p0007_foundation.py tests/test_p0007_config_fields.py tests/test_p0007_review_guards.py tests/test_p00051_migration_upgrade.py tests/test_p0008_action_receipts.py` 84 过，58.46 秒，退出 0。B 锁内刷新后拒绝旧版，最终 v2、已改名、仍启用。验证回滚不额外增加版本，跨货主引用分别返回一个或两个可见物料。三种模板经 HTTP 预览、按所选区域执行、重放、复查已存在状态。包含空库安装及 0017 存量库存升级对账。

## 0077 带数据接续

`./wms test -vv --tb=short tests/p0009_definition_upgrade.py`，1 过，8.38 秒，退出 0。临时库先迁到 0077，用 git archive 提取 e88f2a0 的原始后端源码，核实实际加载路径，录入业务原因和物料分类，分别修改和停用。两条定义、四条审计逐列一致，340 字说明未截断，两个 v2 基线没有伪造创建者或 v1。升级后原原因可接续至 v3。该场景十张库存相关表为空，未把空表比较当成带库存升级验证。阶段七仍需带在办业务的综合升级。

## 控制台

`./wms web-check && make capabilities docs-check` 退出 0，TypeScript、ESLint、80 项单测、216 项能力与文档核查通过。`./wms browser --build e2e/p0009-config.spec.ts e2e/p0007-foundation.spec.ts e2e/p0008-opening.spec.ts` 退出 0，6 项 Chromium 通过（1.3 分钟）。覆盖定义、伙伴、向导、240 个库位、批量导入、跨页检索、两表期初与独立审批。新增场景在[配置中心](center.png)选择企业集成及流程制造，取消余料退回区，SQL 核实 FEED、RAW 已创建且无 RETURNS，再创建及修改分类，核实[新旧版本](versions.png)。运行模式调整引导，不代表配置了真实外部系统。

## DEV 切换

在本轮实例中停止原 DEV，./wms migrate 退出 0，生成私有备份 factoryflow_dev-20261229-113133.dump，并核对归档目录。升级前后 3 个账号、18 条定义、0 行库存余额。18 条留存记录的身份、代码、分组、名称、说明、顺序、启用状态及版本逐列相等，原操作者未知。启动 18800，/health/ready 数据库 ok，/app/config 指向 index-DmPFJ7vu.js。TEST 零连接，无临时库或等待锁。未使用试用库或原验收站。
