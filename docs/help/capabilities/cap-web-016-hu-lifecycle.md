# CAP-WEB-016 — 容器（HU）生命周期

**契约版本：** 1.0.0  **副作用级别：** write  **权限：** `hu.write`

## 用途

创建容器并改变其内容：装载、卸载、嵌套、解除嵌套、拆分、合并、换装。

## 输入

| 字段 | 说明 |
|---|---|
| `action` | `create/load/unload/nest/unnest/split/merge/repack` |
| `command_ref` | 除 `create/nest/unnest` 外的动作必填，且与信封引用一致 |
| `hu_id` / `new_hu_id` / `to_hu_id` / `target_hu_id` / `parent_hu_id` | 相关容器 |
| `identity_id` / `location_id` / `qty` | 内容与位置 |
| `allow_held` / `reason` | 受控例外与原因 |

## 输出

`{hu_id,code,state,location_id,parent_hu_id}`。

## 规则

- 每个动作都是**守恒身份转换**，由 `hu_service` 实现；占用中的容器拒绝内容变更。
- 缺字段是带原因的拒绝，不是 500。
- 容器内容与库存身份一致：不存在第二套内容模型。

## 相关

- 页面—能力映射：`docs/product/p0006.3-console-capability-map.md`
- 统一提交生命周期：`web/src/api/submission.ts`
