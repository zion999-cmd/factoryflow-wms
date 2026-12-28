import { Alert, Button, Card, Drawer, Form, Input, InputNumber, Space, Table, Tag, Typography } from 'antd';
import { useState } from 'react';
import { useSession } from '../../app/session-context';
import { invokeRead } from '../../api/commands';
import { ObjectPicker, type ObjectPickerProps } from '../../components/console/ObjectPicker';
import { OperationForm } from '../../components/console/OperationForm';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { useConsoleQuery } from '../../components/console/useConsoleQuery';
import { StatusTag } from '../../components/StatusTag';
import { planMessage } from './replenishmentFacts';

const cap = 'CAP-IE-001';
const query = 'CAP-IE-006';
const required = [{ required: true, message: '请填写此项' }];
type Rule = {
  id: number; sku: string; owner_code: string; source: string | null; target: string;
  min_level: string; target_level: string; safety_stock: string; batch_qty: string | null;
  enabled: boolean; uom: string;
};
type Work = { assigned_to?: string; task_id: number; task_no: string; kind: string; state: string;
  source: string; target: string; qty: string; uom: string };
type Plan = { suggested_qty: string; source_code: string; source_location_id: number; reasons: string[]; present: string;
  free: string; booked: string; reserved: string };
type Result<T> = { total: number; rows: T[] };

function ProductField(props: ObjectPickerProps) {
  const form = Form.useFormInstance();
  const owner = Form.useWatch('owner_id', form);
  return <ObjectPicker {...props} ownerId={owner} disabled={!owner} onChange={(id, row) => {
    props.onChange?.(id, row);
    form.setFieldValue('uom', row?.uom);
  }} />;
}

function NewRule({ warehouse, done }: { warehouse: number; done: () => void }) {
  const { scope } = useSession();
  return <OperationForm clearOnClose capabilityId={cap} title="新建补货策略" buttonLabel="新建策略"
    buttonProps={{ type: 'primary', size: 'small' }} base={{ action: 'create_rule', warehouse_id: warehouse }}
    description="目标量高于最小量。来源留空时自动查找可用储位。安全库存保留在来源库位。"
    fields={[
      { name: 'owner_id', label: '货主', initialValue: scope.ownerId ?? undefined, rules: required,
        render: form => <ObjectPicker kind="owner" disabled={!!scope.ownerId}
          onChange={() => form.setFieldsValue({ product_id: undefined, uom: undefined })} /> },
      { name: 'product_id', label: '物料', rules: required, render: () => <ProductField kind="product" /> },
      { name: 'uom', label: '基本单位', rules: required, render: () => <Input readOnly /> },
      { name: 'from_location_id', label: '来源库位', render: () => <ObjectPicker kind="location" warehouseId={warehouse} /> },
      { name: 'to_location_id', label: '目标库位', rules: required,
        render: () => <ObjectPicker kind="location" warehouseId={warehouse} /> },
      ...Object.entries({ min_level: '最小量', target_level: '目标量', safety_stock: '安全库存',
        batch_qty: '补货批量' }).map(([name, label], i) => ({
        name, label,
        rules: i < 2 ? required : [], render: () => <InputNumber stringMode min="0" style={{ width: '100%' }} />,
      })),
    ]} payload={values => Object.fromEntries(Object.entries(values).filter(([, value]) => value != null))}
    onDone={done} />;
}

export function ReplenishmentWorkbench() {
  const { scope, canAll } = useSession();
  if (!canAll(['task.read','stock.read'])) return <Alert type="info" message="补货与退料需要任务、库存查询权限。" />;
  if (!scope.warehouseId) return <Alert type="info" message="请先在顶部选择补货仓库。" />;
  return <Rules key={[scope.warehouseId, scope.ownerId].join('-')} warehouse={scope.warehouseId} />;
}

function Rules({ warehouse }: { warehouse: number }) {
  const { scope, canAll } = useSession();
  const configure = canAll(['task.write', 'strategy.manage']);
  const [selected, setSelected] = useState<number>();
  const rules = useConsoleQuery(async (token, filters) =>
    (await invokeRead<Result<Rule>>(token, query, { action: 'list_rules', ...filters, owner_id: scope.ownerId ?? undefined })).result);
  return <Card size="small" title="补货策略" extra={<Space wrap>
    <Input.Search allowClear placeholder="物料、货主或目标库位" maxLength={120} onSearch={search => rules.apply({ search })} />
    <Button size="small" onClick={() => void rules.reload()}>刷新</Button>
    {configure && <NewRule warehouse={warehouse} done={() => { rules.setPage(0); void rules.reload(); }} />}
  </Space>}>
    {rules.error && <Alert type="error" message={rules.error} />}
    <Table<Rule> size="small" rowKey="id" loading={rules.loading} dataSource={rules.rows.rows ?? []}
      pagination={{ total: rules.total, current: rules.page + 1, pageSize: rules.pageSize,
        showSizeChanger: false, onChange: page => rules.setPage(page - 1) }} columns={[
        { title: '物料', dataIndex: 'sku' }, { title: '货主', dataIndex: 'owner_code' },
        { title: '来源', dataIndex: 'source', render: value => value ?? '自动选择' },
        { title: '目标库位', dataIndex: 'target' },
        { title: '最小量 / 目标量', render: (_, r) => [r.min_level, r.target_level].join(' / ') + ' ' + r.uom },
        { title: '安全库存', dataIndex: 'safety_stock' },
        { title: '批量', dataIndex: 'batch_qty', render: v => v ?? '不限' },
        { title: '状态', render: (_, r) => <Tag color={r.enabled ? 'green' : undefined}>{r.enabled ? '启用' : '停用'}</Tag> },
        { title: '操作', render: (_, r) => <Space>
          <Button size="small" onClick={() => setSelected(r.id)}>补货与任务</Button>
          {configure && <OperationForm capabilityId={cap} title="切换策略状态" buttonLabel={r.enabled ? '停用' : '启用'}
            base={{ action: 'set_rule_enabled', rule_id: r.id, enabled: !r.enabled }} fields={[]}
            description={r.sku + ' · ' + r.target} onDone={() => void rules.reload()} />}
        </Space> },
      ]} />
    <Drawer open={!!selected} title="补货与退料" width={920} onClose={() => setSelected(undefined)}>
      {selected && <Detail key={selected} id={selected} warehouse={warehouse} />}
    </Drawer>
  </Card>;
}

function Detail({ id, warehouse }: { id: number; warehouse: number }) {
  const { scope, can, canAll, session } = useSession();
  const organize = can('task.write');
  const execute = canAll(['task.execute','task.post']);
  const [plan, setPlan] = useState<Plan>();
  const detail = useCapabilityRead<Result<Rule>>(query, { action: 'list_rules', rule_id: id,
    warehouse_id: warehouse, owner_id: scope.ownerId ?? undefined });
  const tasks = useConsoleQuery(async (token, filters) =>
    (await invokeRead<Result<Work>>(token, query, { action: 'list_tasks', rule_id: id,
      ...filters, owner_id: scope.ownerId ?? undefined })).result);
  const row = detail.data?.rows[0];
  const done = () => {
    setPlan(undefined);
    tasks.setPage(0);
    void tasks.reload();
    void detail.reload();
  };
  if (!row) return <Alert type="info" message={detail.error ?? (detail.loading ? '正在核对策略' : '策略不可用，请刷新列表。')} />;
  const subject = row.sku + ' · ' + row.owner_code + ' · ' + row.target;
  const amount = { name: 'qty', label: '作业数量（' + row.uom + '）', rules: required,
    render: () => <InputNumber stringMode min="0" style={{ width: '100%' }} /> };
  return <Space direction="vertical" style={{ width: '100%' }} size={16}>
    <Typography.Text strong>{subject}</Typography.Text>
    <Space wrap>
      {organize && row.enabled && <OperationForm capabilityId={cap} title="计算补货需求" buttonLabel="计算需求"
        base={{ action: 'evaluate', rule_id: id }} fields={[]} description="记录水位建议，未下达任务。"
        onDone={result => setPlan((result as { evaluation: Plan }).evaluation)} />}
      {organize && row.source && <OperationForm clearOnClose capabilityId={cap} title="安排退料" buttonLabel="安排退料"
        base={{ action: 'return_to_reserve', rule_id: id }} fields={[amount, { name: 'reason', label: '退料原因', rules: required }]}
        description={row.target + ' → ' + row.source} onDone={done} />}
      <Button onClick={done}>刷新</Button>
    </Space>
    {plan && <Card size="small" title={'目标位在手 ' + plan.present + ' · 可用 ' + plan.free +
      ' · 预占 ' + plan.reserved + ' · 待补 ' + plan.booked + ' ' + row.uom}>
      <Space wrap>{planMessage(plan, row.uom)}
        {organize && Number(plan.suggested_qty) > 0 && row.enabled && <OperationForm clearOnClose capabilityId={cap}
          title="下达补货任务" buttonLabel="下达补货任务" buttonProps={{ type: 'primary' }}
          description={plan.source_code + ' → ' + row.target + '，提交时重新检查来源与可用量。'}
          base={{ action: 'create_task', rule_id: id, from_location_id: plan.source_location_id }}
          fields={[{ ...amount, initialValue: plan.suggested_qty }]} onDone={done} />}
      </Space>
    </Card>}
    {tasks.error && <Alert type="error" message={tasks.error} />}
    <Table<Work> size="small" rowKey="task_id" dataSource={tasks.rows.rows ?? []} loading={tasks.loading}
      pagination={{ total: tasks.total, current: tasks.page + 1, pageSize: tasks.pageSize,
        showSizeChanger: false, onChange: page => tasks.setPage(page - 1) }} columns={[
        { title: '任务', dataIndex: 'task_no' },
        { title: '执行人', render: (_, r) => r.assigned_to || '未分派' },
        { title: '类型', render: (_, r) => r.kind === 'replenish' ? '补货' : '退料' },
        { title: '状态', render: (_, r) => <StatusTag state={r.state} /> },
        { title: '来源', dataIndex: 'source' }, { title: '目标', dataIndex: 'target' },
        { title: '数量', render: (_, r) => r.qty + ' ' + r.uom },
        { title: '操作', render: (_, r) => ['created', 'assigned', 'in_progress'].includes(r.state) ? <Space>
          {execute && (!r.assigned_to || r.assigned_to === session?.principal_id) &&
          <OperationForm capabilityId="CAP-IE-007" title="确认实物移交" buttonLabel="确认移交"
            description={r.task_no + ' · ' + r.source + ' → ' + r.target + ' · ' + r.qty + ' ' + r.uom}
            base={{ task_id:r.task_id, task_no:r.task_no, source:r.source, target:r.target, qty:r.qty }}
            fields={[]} onDone={done} />}
          {organize && <OperationForm capabilityId={cap} title="取消未执行任务" buttonLabel="取消任务"
            base={{ action: r.kind === 'replenish' ? 'cancel_task' : 'cancel_put_back', task_id: r.task_id }}
            fields={[{ name: 'reason', label: '原因', rules: required }]} onDone={done} />}
        </Space> : null },
      ]} />
  </Space>;
}
