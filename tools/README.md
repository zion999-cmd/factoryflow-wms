# tools

开发与验证工具。

## rcs-mock

海康机器人 RCS-2000 V4.4 协议模拟服务，用于协议研究与合同测试（P0002）。

- 可运行 Mock：`cd tools/rcs-mock && .venv/bin/python -m rcs_mock`（默认 127.0.0.1:8180）
- 合同测试：仓库根目录 `make contract`（RC-01~RC-12，无需数据库）
- 说明：`tools/rcs-mock/README.md`
- 字段映射与证据等级：`docs/research/rcs-v44-contract-mapping.md`
- 厂商无关契约：`docs/contracts/transport-execution.md`

> 这是协议测试工具，不是生产 Adapter。Mock 通过 ≠ 真实 AGV 联调通过。
> 该 Mock 无数据库，结构上不会写入 FactoryFlow 库存；默认不校验签名。
