# P0007 标准化集成验证

## 1.0 规范化入口

2026-12-23 从 f005dd2 接续。仓库根调用 `backend/.venv/bin/python -m factoryflow.adapters.standard.catalog`
生成 [Schema 与模板](../../../contracts/integration/1.0)。独立环境 backend 下
`.venv/bin/pytest -vv --tb=short tests/test_p0007_standard_mapping.py`，22 passed，退出 0。
两套输入的行号、物料、单位、时间及小数串归一后逐字段相等。含重复行、编码缺失、错目标、
字段冲突、时区、精度、未知字段和协议漂移拒绝。首轮重复引用同对象的明细被首行解析消耗，
已按行隔离再验。这里只验证翻译层，未据此认定完成消息接收、业务执行或实机联调。
