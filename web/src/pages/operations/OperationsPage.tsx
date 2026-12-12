/**
 * Internal operations console (P0006.3 §8): movement, replenishment, cross-warehouse transfer.
 *
 * Movement is a task with a transit state, not a click: starting a movement protects the stock,
 * arrival is a field fact, and only posting moves it. Transfers keep both ends visible - a
 * cross-warehouse transfer is one fact with two warehouses, never two unrelated writes.
 */
import { Alert, Button, Card, Form, Input, InputNumber, Select, Space, Table, Tabs, Tag, Typography } from 'antd';
import { useState } from 'react';
import { Page } from '../../components/Page';
import { usePageBusinessContext } from '../../copilot/page-context';
import { StatusTag } from '../../components/StatusTag';
import { Quantity } from '../../components/Quantity';
import { FactsTable } from '../../components/console/FactsTable';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { IdentityPicker } from '../../components/console/IdentityPicker';
import { OperationForm } from '../../components/console/OperationForm';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { useConsoleQuery } from '../../components/console/useConsoleQuery';
import { useSession } from '../../app/session-context';
import { loadMovements, loadTasks, type TransferRow } from '../../api/console';
import { TaskLines, TaskOperations } from '../inbound/PutawayPage';

export function OperationsPage() {
  const { scope } = useSession();
  usePageBusinessContext({ module: 'operations', warehouseId: scope.warehouseId,
    ownerId: scope.ownerId });
  return (
    <Page
      title="库内作业"
      breadcrumb={['仓储作业', '库内作业']}
      description="移库、补货与跨仓调拨都通过任务执行；开始位移后库存进入在途保护，到达确认与过账是两步。"
    >
      <Tabs
        items={[
          { key: 'move', label: '移库与调拨', children: <MovementWorkbench /> },
          { key: 'replenish', label: '补货与退料', children: <ReplenishmentWorkbench /> },
          { key: 'stacking', label: '堆叠与可达性', children: <StackingWorkbench /> },
        ]}
      />
    </Page>
  );
}

function MovementWorkbench() {
  const { can, scope } = useSession();
  const [search, setSearch] = useState('');
  const query = useConsoleQuery((token, filters) => loadMovements(token, filters), { pageSize: 25 });
  const rows = (query.rows as { rows?: TransferRow[] }).rows ?? [];
  const tasks = useConsoleQuery((token, filters) => loadTasks(token, { ...filters,
    kind: ['move', 'transfer', 'putaway'] }), { pageSize: 25 });

  return (
    <>
      <Card size="small" title="移库 / 调拨单"
        extra={(
          <Space wrap>
            <Input.Search size="small" allowClear placeholder="单号" style={{ width: 200 }}
              value={search} onChange={(event) => setSearch(event.target.value)}
              onSearch={(value) => query.apply({ search: value || undefined })} />
            {can('task.write') && <CreateTransfer onDone={() => void query.reload()} />}
            <Button size="small" onClick={() => void query.reload()}>刷新</Button>
          </Space>
        )}
      >
        {query.error && <Alert type="error" showIcon message={query.error} />}
        <Table<TransferRow>
          size="small"
          rowKey="id"
          loading={query.loading}
          dataSource={rows}
          pagination={{ current: query.page + 1, pageSize: query.pageSize, total: query.total,
            onChange: (page) => query.setPage(page - 1) }}
          columns={[
            { title: '单号', dataIndex: 'order_no', width: 180 },
            { title: '类型', dataIndex: 'kind', width: 140,
              render: (value: string) => (
                <Tag color={value === 'cross_warehouse' ? 'blue' : 'default'}>
                  {value === 'cross_warehouse' ? '跨仓调拨' : '库内移库'}
                </Tag>
              ) },
            { title: '状态', dataIndex: 'state', width: 110,
              render: (value: string) => <StatusTag state={value} /> },
            { title: '来源仓', dataIndex: 'warehouse_code', width: 110 },
            { title: '目标仓', dataIndex: 'to_warehouse_code', width: 110,
              render: (value: string | null) => value ?? '同仓' },
            { title: '数量', dataIndex: 'qty_by_uom', width: 160,
              render: (value: { uom: string; qty: string }[]) => (
                <Space size={4}>{value.map((item) => (
                  <Quantity key={item.uom} value={item.qty} uom={item.uom} />
                ))}</Space>
              ) },
            { title: '行数', width: 70, render: (_: unknown, row) => row.lines.length },
            { title: '差异', width: 80,
              render: (_: unknown, row) => row.variances.length },
            { title: '任务', width: 120,
              render: (_: unknown, row) => row.tasks.map((task) => (
                <Tag key={task.id}>{task.task_no}</Tag>
              )) },
          ]}
          expandable={{
            expandedRowRender: (row) => (
              <Space direction="vertical" style={{ width: '100%' }}>
                <Table
                  size="small"
                  rowKey="line_no"
                  pagination={false}
                  dataSource={row.lines}
                  columns={[
                    { title: '#', dataIndex: 'line_no', width: 50 },
                    { title: '物料', width: 150,
                      render: (_: unknown, line) => line.sku ?? line.product_id },
                    { title: '数量', width: 100,
                      render: (_: unknown, line) => <Quantity value={line.qty} uom={line.uom} /> },
                    { title: '来源库位', dataIndex: 'from_code', width: 140,
                      render: (value: string | null) => value ?? '—' },
                    { title: '目标库位', dataIndex: 'to_code', width: 140,
                      render: (value: string | null) => value ?? '—' },
                    { title: '状态', dataIndex: 'state', width: 100,
                      render: (value: string) => <StatusTag state={value} /> },
                  ]}
                />
                {row.variances.length > 0 && (
                  <Table
                    size="small"
                    rowKey="id"
                    pagination={false}
                    dataSource={row.variances}
                    columns={[
                      { title: '差异', dataIndex: 'kind', width: 120 },
                      { title: '预期', dataIndex: 'expected_qty', width: 90 },
                      { title: '到达', dataIndex: 'arrived_qty', width: 90 },
                      { title: '短缺', dataIndex: 'short_qty', width: 90 },
                      { title: '状态', dataIndex: 'state', width: 100,
                        render: (value: string) => <StatusTag state={value} /> },
                      { title: '原因', dataIndex: 'reason' },
                    ]}
                  />
                )}
                <Space wrap>
                  <OperationForm
                    capabilityId="CAP-MV-003"
                    title={`创建移库任务 ${row.order_no}`}
                    buttonLabel="创建移库任务"
                    buttonProps={{ size: 'small' }}
                    base={{ order_id: row.id }}
                    fields={[]}
                    onDone={() => void tasks.reload()}
                  />
                  <OperationForm
                    capabilityId="CAP-IE-005"
                    title={`跨仓接收 ${row.order_no}`}
                    buttonLabel="接收/短收"
                    buttonProps={{ size: 'small' }}
                    base={{ order_id: row.id }}
                    description="只对已发出并产生在途的调拨有效；到达数量少于发出数量时，差额登记为差异，不会被当成已到货。"
                    fields={[
                      { name: 'warehouse_id', label: '接收仓库',
                        initialValue: scope.warehouseId ?? undefined,
                        rules: [{ required: true, message: '需要仓库' }] },
                      { name: 'task_id', label: '任务编号',
                        rules: [{ required: true, message: '需要任务' }] },
                      { name: 'line_no', label: '任务行', initialValue: 1,
                        rules: [{ required: true, message: '需要任务行' }] },
                      { name: 'qty', label: '到达数量', rules: [{ required: true, message: '需要数量' }] },
                      { name: 'reason', label: '差异原因（不足时）' },
                    ]}
                    payload={(values) => ({
                      action: 'receive',
                      warehouse_id: Number(values.warehouse_id),
                      task_id: Number(values.task_id),
                      line_no: Number(values.line_no),
                      qty: String(values.qty),
                      reason: values.reason || undefined,
                    })}
                    onDone={() => void query.reload()}
                  />
                </Space>
              </Space>
            ),
          }}
        />
      </Card>

      <Card size="small" style={{ marginTop: 12 }} title="移库任务">
        <Table
          size="small"
          rowKey="id"
          loading={tasks.loading}
          dataSource={(tasks.rows as { rows?: import('../../api/console').TaskRow[] }).rows ?? []}
          pagination={{ current: tasks.page + 1, pageSize: tasks.pageSize, total: tasks.total,
            onChange: (page) => tasks.setPage(page - 1) }}
          columns={[
            { title: '任务号', dataIndex: 'task_no', width: 180 },
            { title: '类型', dataIndex: 'kind', width: 100 },
            { title: '状态', dataIndex: 'state', width: 110,
              render: (value: string) => <StatusTag state={value} /> },
            { title: '执行人', dataIndex: 'assigned_to', width: 120,
              render: (value: string | null) => value ?? '未分派' },
            { title: '已确认', dataIndex: 'confirmed_lines', width: 90 },
            { title: '已过账', dataIndex: 'posted_lines', width: 90 },
          ]}
          expandable={{
            expandedRowRender: (row) => (
              <Space direction="vertical" style={{ width: '100%' }}>
                <TaskLines row={row} />
                <Space wrap>
                  <OperationForm
                    capabilityId="CAP-TASK-011"
                    title={`开始位移 ${row.task_no}`}
                    buttonLabel="开始位移"
                    buttonProps={{ size: 'small' }}
                    base={{ task_id: row.id }}
                    description="开始位移后库存进入在途保护：既不在来源可用，也不算到达。"
                    fields={[{ name: 'device', label: '设备（可选）' }]}
                    onDone={() => void tasks.reload()}
                  />
                  <TaskOperations task={row} onChanged={() => void tasks.reload()} />
                  <OperationForm
                    capabilityId="CAP-TASK-012"
                    title={`停滞诊断 ${row.task_no}`}
                    buttonLabel="停滞诊断"
                    buttonProps={{ size: 'small', type: 'link' }}
                    base={{ task_id: row.id }}
                    fields={[]}
                    description="诊断只读：超时不会自动判定到达或丢失。"
                    onDone={() => void tasks.reload()}
                  />
                  <OperationForm
                    capabilityId="CAP-MV-002"
                    title={`补偿已过账移库 ${row.task_no}`}
                    buttonLabel="补偿（需审批）"
                    buttonProps={{ size: 'small', danger: true }}
                    base={{ task_id: row.id }}
                    description="补偿是新的反向过账，必须携带审批令牌；同一行不能重复补偿。"
                    fields={[{ name: 'reason', label: '原因', rules: [{ required: true, message: '需要原因' }] }]}
                    payload={(values) => ({ ...values, action: 'compensate' })}
                    onDone={() => void tasks.reload()}
                  />
                </Space>
              </Space>
            ),
          }}
        />
      </Card>
    </>
  );
}

function CreateTransfer({ onDone }: { onDone: () => void }) {
  const { scope } = useSession();
  const [crossWarehouse, setCrossWarehouse] = useState(false);
  return (
    <OperationForm
      capabilityId="CAP-WEB-015"
      title="创建移库 / 调拨单"
      buttonLabel="创建移库单"
      buttonProps={{ size: 'small' }}
      description="库内移动保持货权；跨仓调拨必须指定目标仓，发出后进入在途。"
      fields={[
        { name: 'order_no', label: '单号', rules: [{ required: true, message: '需要单号' }] },
        { name: 'kind', label: '类型', initialValue: 'internal',
          render: () => (
            <select className="ant-input" defaultValue="internal"
              onChange={(event) => setCrossWarehouse(event.target.value === 'cross_warehouse')}>
              <option value="internal">库内移库</option>
              <option value="cross_warehouse">跨仓调拨</option>
            </select>
          ) },
        { name: 'to_warehouse_id', label: '目标仓（跨仓时）', help: '必须是你有权限的仓库' },
        { name: 'reason', label: '原因（可选）' },
        { name: 'lines', label: '明细行', initialValue: [{ qty: '', uom: 'EA' }],
          help: '库存身份从真实库存中选择，来源库位取该库存所在库位；目标库位由你选择。',
          render: () => <MovementLines crossWarehouse={crossWarehouse} /> },
      ]}
      payload={(values) => {
        const lines = ((values.lines as Record<string, unknown>[]) ?? []).map((line) => ({
          identity_id: Number(line.identity_id),
          qty: String(line.qty),
          uom: line.uom || 'EA',
          // Omitted, not null: the server derives the source from the stock identity, and a
          // `null` id is not a valid location reference.
          ...(line.from_location_id ? { from_location_id: Number(line.from_location_id) } : {}),
          ...(line.to_location_id ? { to_location_id: Number(line.to_location_id) } : {}),
        }));
        return {
          order_no: values.order_no,
          warehouse_id: scope.warehouseId ?? undefined,
          to_warehouse_id: crossWarehouse && values.to_warehouse_id
            ? Number(values.to_warehouse_id) : undefined,
          kind: crossWarehouse ? 'cross_warehouse' : 'internal',
          reason: values.reason || undefined,
          lines,
        };
      }}
      onDone={onDone}
    />
  );
}

/**
 * The stock identity carries the source location: a move starts where the goods actually are,
 * so the operator picks the stock and the screen fills the source from that fact. Only the
 * destination is a decision, and it is chosen from the location picker.
 */
function IdentityWithSource({ fieldName }: { fieldName: number }) {
  const { scope } = useSession();
  const form = Form.useFormInstance();
  return (
    <IdentityPicker warehouseId={scope.warehouseId} ownerId={scope.ownerId}
      allocatableOnly placeholder="库存身份"
      onChange={(identityId, row) => {
        form.setFieldValue(['lines', fieldName, 'identity_id'], identityId);
        form.setFieldValue(['lines', fieldName, 'from_location_id'],
          row?.location_id ?? undefined);
      }} />
  );
}

/**
 * Movement lines: a real stock identity plus a target location, no typed database ids.
 *
 * For an internal move the destination is in the same warehouse, so the picker stays inside it.
 * A cross-warehouse transfer legitimately targets another warehouse the caller is authorised
 * for, so the picker must not be narrowed to the current one.
 */
function MovementLines({ crossWarehouse }: { crossWarehouse: boolean }) {
  const { scope } = useSession();
  const targetWarehouseId = crossWarehouse ? null : scope.warehouseId;
  return (
    <Form.List name="lines">
      {(fields, { add, remove }) => (
        <Space direction="vertical" style={{ width: '100%' }} size={6}>
          {fields.map((field) => (
            <Space key={field.key} wrap align="baseline">
              <Form.Item name={[field.name, 'identity_id']}
                rules={[{ required: true, message: '选择库存' }]} noStyle>
                <IdentityWithSource fieldName={field.name} />
              </Form.Item>
              <Form.Item name={[field.name, 'qty']}
                rules={[{ required: true, message: '数量' }]} noStyle>
                <InputNumber min={0.0001} placeholder="数量" style={{ width: 110 }} />
              </Form.Item>
              <Form.Item name={[field.name, 'uom']} noStyle initialValue="EA">
                <Input placeholder="单位" style={{ width: 80 }} />
              </Form.Item>
              <Form.Item name={[field.name, 'from_location_id']} noStyle>
                <ObjectPicker kind="location" placeholder="来源库位（自动取库存所在库位）"
                  warehouseId={scope.warehouseId} style={{ width: 210 }} />
              </Form.Item>
              <Form.Item name={[field.name, 'to_location_id']}
                rules={[{ required: true, message: '选择目标库位' }]} noStyle>
                <ObjectPicker kind="location" placeholder="目标库位"
                  warehouseId={targetWarehouseId} style={{ width: 170 }} />
              </Form.Item>
              <Button size="small" danger type="link" onClick={() => remove(field.name)}>删除</Button>
            </Space>
          ))}
          <Button size="small" onClick={() => add({ qty: 1, uom: 'EA' })}>增加一行</Button>
        </Space>
      )}
    </Form.List>
  );
}

function ReplenishmentWorkbench() {
  const { scope } = useSession();
  const [ruleId, setRuleId] = useState<number | null>(null);
  const rules = useCapabilityRead<Record<string, unknown>[]>(
    'CAP-IE-001', scope.warehouseId
      ? { action: 'list_rules', warehouse_id: scope.warehouseId } : null,
    (result) => (Array.isArray(result) ? result as Record<string, unknown>[]
      : ((result as { rows?: Record<string, unknown>[] }).rows ?? [])),
  );
  const tasks = useCapabilityRead<Record<string, unknown>[]>(
    'CAP-IE-001', ruleId ? { action: 'list_tasks', rule_id: ruleId } : null,
    (result) => (Array.isArray(result) ? result as Record<string, unknown>[]
      : ((result as { rows?: Record<string, unknown>[] }).rows ?? [])),
  );
  return (
    <Space direction="vertical" style={{ width: '100%' }} size={12}>
      <Card size="small" title="补货策略"
        extra={(
          <Space>
            <OperationForm
              capabilityId="CAP-IE-001"
              title="新建补货策略"
              buttonLabel="新建策略"
              buttonProps={{ type: 'primary', size: 'small' }}
              base={{ action: 'create_rule' }}
              description="最小量 / 目标量 / 安全库存来自补货规则；推荐不等于执行。"
              fields={[
                { name: 'warehouse_id', label: '仓库', initialValue: scope.warehouseId ?? undefined,
                  rules: [{ required: true, message: '需要仓库' }] },
                { name: 'owner_id', label: '货主', rules: [{ required: true, message: '需要货主' }],
                  render: () => <ObjectPicker kind="owner" /> },
                { name: 'product_id', label: '物料', rules: [{ required: true, message: '需要物料' }],
                  render: () => <ObjectPicker kind="product" /> },
                { name: 'from_location_id', label: '来源库位',
                  render: () => <ObjectPicker kind="location" /> },
                { name: 'to_location_id', label: '目标库位',
                  rules: [{ required: true, message: '需要目标库位' }],
                  render: () => <ObjectPicker kind="location" /> },
                { name: 'min_level', label: '最小量', rules: [{ required: true, message: '需要最小量' }] },
                { name: 'target_level', label: '目标量', rules: [{ required: true, message: '需要目标量' }] },
                { name: 'uom', label: '单位', initialValue: 'EA' },
              ]}
              onDone={() => void rules.reload()}
            />
            <OperationForm
              capabilityId="CAP-IE-001"
              title="计算补货需求"
              buttonLabel="计算需求"
              buttonProps={{ size: 'small' }}
              base={{ action: 'evaluate' }}
              description="评估是只读的：给出建议数量与来源，不创建任务。"
              fields={[
                { name: 'rule_id', label: '补货策略',
                  rules: [{ required: true, message: '先选择策略' }],
                  initialValue: ruleId ?? (Number((rules.data ?? [])[0]?.id ?? 0) || undefined),
                  render: () => (
                    // Form.Item injects value/onChange: use the Select control, not a raw <select>
                    <Select
                      placeholder="选择补货策略"
                      options={(rules.data ?? []).map((row) => ({
                        value: Number(row.id),
                        label: `策略 ${row.id} · 物料 ${row.product_id}`,
                      }))}
                    />
                  ) },
              ]}
              payload={(values) => ({ action: 'evaluate',
                rule_id: Number(values.rule_id) })}
              onDone={() => void tasks.reload()}
            />
          </Space>
        )}
      >
        {rules.error && <Alert type="warning" showIcon message={rules.error} />}
        <Table
          size="small"
          rowKey={(row) => String(row.id ?? row.code)}
          pagination={false}
          dataSource={rules.data ?? []}
          columns={[
            { title: '策略', dataIndex: 'code', width: 140,
              render: (value: string | undefined, row) => value ?? String(row.id ?? '—') },
            { title: '物料', dataIndex: 'product_id', width: 100 },
            { title: '最小量', dataIndex: 'min_level', width: 100 },
            { title: '目标量', dataIndex: 'target_level', width: 100 },
            { title: '安全库存', dataIndex: 'safety_stock', width: 100 },
            { title: '单位', dataIndex: 'uom', width: 80 },
            { title: '选择', width: 80, render: (_: unknown, row) => (
              <Button size="small" type={ruleId === Number(row.id) ? 'primary' : 'default'}
                onClick={() => setRuleId(Number(row.id))}>
                {ruleId === Number(row.id) ? '已选' : '查看任务'}
              </Button>
            ) },
            { title: '启用', dataIndex: 'enabled', width: 80,
              render: (value: boolean | undefined) => (value ? <Tag color="green">启用</Tag>
                : <Tag>停用</Tag>) },
            { title: '操作', width: 160, render: (_: unknown, row) => (
              <OperationForm
                capabilityId="CAP-IE-001"
                title="切换策略状态"
                buttonLabel={row.enabled ? '停用' : '启用'}
                buttonProps={{ size: 'small', type: 'link' }}
                base={{ action: 'set_rule_enabled', rule_id: row.id,
                  enabled: !row.enabled }}
                fields={[]}
                onDone={() => void rules.reload()}
              />
            ) },
          ]}
        />
      </Card>

      <Card size="small" title="补货与退料任务">
        <Table
          size="small"
          rowKey={(row) => String(row.id ?? row.task_no)}
          pagination={false}
          dataSource={tasks.data ?? []}
          columns={[
            { title: '任务', dataIndex: 'task_no', width: 170 },
            { title: '类型', dataIndex: 'kind', width: 120 },
            { title: '状态', dataIndex: 'state', width: 110,
              render: (value: string) => <StatusTag state={value} /> },
            { title: '来源', dataIndex: 'from_location_id', width: 110 },
            { title: '目标', dataIndex: 'to_location_id', width: 110 },
            { title: '数量', dataIndex: 'qty', width: 100 },
            { title: '操作', width: 200, render: (_: unknown, row) => (
              <Space>
                <OperationForm
                  capabilityId="CAP-IE-001"
                  title="确认补货任务"
                  buttonLabel="确认"
                  buttonProps={{ size: 'small' }}
                  base={{ action: 'confirm_task', task_id: row.id }}
                  fields={[]}
                  onDone={() => void tasks.reload()}
                />
                <OperationForm
                  capabilityId="CAP-IE-001"
                  title="取消补货任务"
                  buttonLabel="取消"
                  buttonProps={{ size: 'small', danger: true }}
                  base={{ action: 'cancel_task', task_id: row.id }}
                  fields={[{ name: 'reason', label: '原因' }]}
                  onDone={() => void tasks.reload()}
                />
              </Space>
            ) },
          ]}
        />
      </Card>
    </Space>
  );
}

function StackingWorkbench() {
  const [locationId, setLocationId] = useState<number | null>(null);
  const reach = useCapabilityRead<Record<string, unknown>>(
    'CAP-RES-011', locationId ? { action: 'reachability', location_id: locationId } : null);
  return (
    <Card size="small" title="堆叠可达性与重排"
      extra={<ObjectPicker kind="location" placeholder="库位" onChange={setLocationId} />}>
      <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
        上层货被压住时，取货必须先重排。可达性按现场堆叠计算；重排会生成任务并仍按移库过账。
      </Typography.Paragraph>
      {reach.error && <Alert type="warning" showIcon message={reach.error} />}
      {reach.data && <FactsTable data={reach.data as Record<string, unknown>} />}
    </Card>
  );
}
