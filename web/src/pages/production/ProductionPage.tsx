import { Alert, Button, Card, Drawer, Form, Input, Select, Space, Table, Tag, Typography } from 'antd';
import { type ComponentRef, useRef, useState } from 'react';
import { useSession } from '../../app/session-context';
import { invokeRead } from '../../api/commands';
import { Page } from '../../components/Page';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { OperationForm } from '../../components/console/OperationForm';
import { useConsoleQuery } from '../../components/console/useConsoleQuery';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { usePageBusinessContext } from '../../copilot/page-context';
import { Settlement } from './Settlement';
import { NoticePanel } from './NoticePanel';
import { FeedPanel } from './FeedPanel';
import { DocumentReview } from '../approvals/DocumentReview';
import { localTime, quantities, scopeKey, states, type Material, type Production } from './facts';

const write = 'CAP-PROD-002';
const read = 'CAP-PROD-001';
const required = [{ required: true, message: '请填写此项' }];
const custody = [{ value: 'wms', label: '仓库管理线边库存' }, { value: 'mes', label: '交接后由制造系统管理' }];
const priorities = [{ value: 'normal', label: '普通' }, { value: 'urgent', label: '紧急' }];
type Listing = { rows: Production[]; total: number };
type Projection = {
  as_of: string; ready: boolean; required_at: string;
  rows: { sku: string; uom: string; qty: string; sales: string; production: string; available: string;
    issued: string; covered: string; blocked_claim: string;
    positions: { location: string; qty: string; usable: boolean; lot?: string; serial?: string }[];
    remaining: string; gap: string; scheduled: string; expected: string; delayed: string; later_or_unknown: string;
    expires_before_need: string; prior_gap: string; at_risk_if_prioritised: string }[];
};

function Materials({ value, onChange, owner }: {
  value?: Material[]; onChange?: (items: Material[]) => void; owner?: number | null;
}) {
  const rows = value ?? [{ qty: '' }];
  const patch = (index: number, fields: Partial<Material>) => {
    onChange?.(rows.map((row, i) => i === index ? { ...row, ...fields } : row));
  };
  return <Space direction="vertical">
    {rows.map((row, index) => <Space key={index}>
      <ObjectPicker kind="product" disabled={!owner} ownerId={owner} value={row.product_id}
        placeholder="检索物料" style={{ width: 240 }} onChange={(id, p) =>
          patch(index, { product_id: id ?? undefined, uom: p?.uom, sku: p?.code })} />
      <Input value={row.qty} placeholder="需求数量" style={{ width: 155 }} addonAfter={row.uom || '单位'}
        onChange={e => patch(index, { qty: e.target.value })} />
      <Button disabled={rows.length === 1} onClick={() => onChange?.(rows.filter((_, i) => i !== index))}>移除</Button>
    </Space>)}
    <Button disabled={rows.length >= 100} onClick={() => onChange?.([...rows, { qty: '' }])}>增加物料</Button>
  </Space>;
}

function WorkLines({ value, onChange, owner }: { value?: Material[]; onChange?: (items: Material[]) => void; owner?: number }) {
  const selected = Form.useWatch('owner_id', Form.useFormInstance());
  return <Materials value={value} onChange={onChange} owner={owner ?? selected} />;
}

function EditOrder({ row, done }: { row?: Production; done: () => void }) {
  const { scope } = useSession();
  const change = row !== undefined;
  const title = change ? '修订生产需求' : '登记生产需求';
  return <OperationForm clearOnClose capabilityId={write} buttonLabel={title} title={title}
    buttonProps={{ size: 'small', type: change ? 'default' : 'primary' }}
    description="按已展开的工单物料清单登记。保存草稿不会预占、发料或扣减库存。修订需重新核对审批。"
    fields={[
      { name: 'order_no', label: '工单号', rules: required, initialValue: row?.order_no,
        render: () => <Input maxLength={64} disabled={change} /> },
      { name: 'owner_id', label: '货主', rules: required, initialValue: row?.owner_id ?? scope.ownerId,
        render: form => <ObjectPicker kind="owner" disabled={change || !!scope.ownerId}
          onChange={() => form.setFieldValue('lines', [{ qty: '' }])} /> },
      { name: 'location_id', label: '供料点', rules: required, initialValue: row?.location_id,
        render: () => <ObjectPicker kind="location" warehouseId={scope.warehouseId} placeholder="选择生产缓存或线边供料库位" /> },
      { name: 'required_at', label: '需求时刻（本地）', rules: required,
        initialValue: row ? localTime(row.required_at) : undefined,
        render: () => <Input type="datetime-local" step={1} /> },
      { name: 'priority', label: '优先级', initialValue: row?.priority ?? 'normal',
        render: () => <Select options={priorities} /> },
      { name: 'custody', label: '线边库存责任', initialValue: row?.custody, rules: required,
        render: () => <Select options={custody} placeholder="按实施约定选择" /> },
      { name: 'lines', label: '物料需求', initialValue: row?.lines ?? [{ qty: '' }], rules: required,
        render: () => <WorkLines owner={row?.owner_id} /> },
      { name: 'note', label: '备注', initialValue: row?.note ?? '' },
      ...(change ? [{ name: 'reason', label: '修订原因', rules: required }] : []),
    ]}
    payload={v => ({
      ...(row ? { action: 'revise', ...scopeKey(row), reason: v.reason }
        : { action: 'create', warehouse_id: scope.warehouseId, order_no: v.order_no, owner_id: v.owner_id }),
      required_at: new Date(String(v.required_at)).toISOString(), location_id: v.location_id,
      priority: v.priority, custody: v.custody, note: v.note || undefined, lines: quantities(v.lines as Material[]),
    })} onDone={done} />;
}

function Plan({ body }: { body: Record<string, unknown> }) {
  const { data, loading, error, reload } = useCapabilityRead<Projection>('CAP-PROD-003', body);
  if (error) return <Alert type="error" message={error} />;
  if (!data || loading) return <Typography.Text>正在核实库存与未结需求…</Typography.Text>;
  return <Card size="small" title={data.ready ? '当前可齐套' : '当前有缺口'}
    extra={<Button size="small" onClick={reload}>重新测算</Button>}>
    <Typography.Paragraph type="secondary">
      测算于 {new Date(data.as_of).toLocaleString()}，需求时刻 {new Date(data.required_at).toLocaleString()}。
      先保障原有未占用需求。已预占部分已从可分配量扣除。到货计划不计入当前齐套。
    </Typography.Paragraph>
    <Table size="small" dataSource={data.rows} rowKey="product_id" scroll={{ x: 1770 }} pagination={false}
      columns={[
        { title: '物料', dataIndex: 'sku', fixed: 'left', width: 135 },
        { title: '单位', dataIndex: 'uom' }, { title: '本次需求', dataIndex: 'qty' },
        { title: '缺口', dataIndex: 'gap' }, { title: '剩余可供', dataIndex: 'remaining' },
        { title: '可分配', dataIndex: 'available' }, { title: '到时失效', dataIndex: 'expires_before_need' },
        { title: '销售争用', dataIndex: 'sales' }, { title: '其他工单', dataIndex: 'production' },
        { title: '原有缺口', dataIndex: 'prior_gap' }, { title: '插单影响量', dataIndex: 'at_risk_if_prioritised' },
        { title: '本单已出账', dataIndex: 'issued' },
        { title: '本单有效占用', dataIndex: 'covered' }, { title: '本单受阻占用', dataIndex: 'blocked_claim' },
        { title: '到时已预约', dataIndex: 'scheduled' }, { title: '到时仅预告', dataIndex: 'expected' },
        { title: '逾期未到', dataIndex: 'delayed' }, { title: '较晚或未知', dataIndex: 'later_or_unknown' },
      ]} />
    {data.rows.some(line => line.positions.length > 0) && <Table size="small" pagination={{ pageSize: 8, hideOnSinglePage: true }}
      dataSource={data.rows.flatMap(line => line.positions.map((pos, index) =>
        ({ ...pos, key: line.sku + '-' + index, sku: line.sku, uom: line.uom })))}
      columns={[{ title: '预占物料', dataIndex: 'sku' }, { title: '库位', dataIndex: 'location' },
        { title: '批次 / 序列号', render: (_, pos) => [pos.lot, pos.serial].filter(Boolean).join(' / ') || '—' },
        { title: '本单占用', render: (_, pos) => pos.qty + ' ' + pos.uom },
        { title: '供料状态', render: (_, pos) => pos.usable ? '有效占用' : '受阻，核实质量、库位和效期' }]} />}
    <Typography.Text type="secondary">插单影响量表示优先本次会使其他需求失去覆盖的数量。测算不执行调配，也不代表生产交期。</Typography.Text>
  </Card>;
}

function Simulation() {
  const { scope } = useSession();
  const [open, show] = useState(false);
  const [body, setBody] = useState<Record<string, unknown>>();
  const [run, setRun] = useState(0);
  const [owner, setOwner] = useState(scope.ownerId);
  const [time, setTime] = useState('');
  const [lines, setLines] = useState<Material[]>([{ qty: '' }]);
  const [error, setError] = useState('');
  return <>
    <Button size="small" onClick={() => show(true)}>突发需求测算</Button>
    <Drawer title="突发需求测算" width={1000} open={open} onClose={() => show(false)}>
      <Space direction="vertical" style={{ width: '100%' }} size="middle">
        <Space wrap>
          <ObjectPicker kind="owner" value={owner} placeholder="选择需求货主" disabled={!!scope.ownerId}
            onChange={id => { setOwner(id); setLines([{ qty: '' }]); setBody(undefined); }} />
          <label>需求时刻（本地） <Input type="datetime-local" value={time}
            onChange={e => { setTime(e.target.value); setBody(undefined); }} /></label>
        </Space>
        <Materials value={lines} owner={owner} onChange={v => { setLines(v); setBody(undefined); }} />
        <Button type="primary" disabled={!owner || !time} onClick={() => {
          try {
            setRun(previous => previous + 1);
            setBody({ warehouse_id: scope.warehouseId, owner_id: owner, required_at: new Date(time).toISOString(),
              lines: quantities(lines) });
            setError('');
          } catch { setError('请核实物料、单位、需求数量和需求时间。'); }
        }}>只读测算</Button>
        {error && <Alert type="error" message={error} />}
        {body && <Plan key={run} body={body} />}
      </Space>
    </Drawer>
  </>;
}

export function ProductionDetail({ id, analyse, reload }: { id: number; analyse: boolean; reload: () => void }) {
  const { can } = useSession();
  const { data, loading, error, reload: refresh } = useCapabilityRead<Listing>(read, { order_id: id });
  const row = data?.rows.find(item => item.id === id);
  if (error) return <Alert type="error" message={error} />;
  if (loading) return <Typography.Text>正在重读工单…</Typography.Text>;
  if (!row) return <Alert type="warning" message="当前范围无法读取该工单。" />;
  const done = () => { void refresh(); reload(); };
  const draft = row.state === 'draft' && can('production.write');
  return <Space direction="vertical" style={{ width: '100%' }} key={row.version}>
    <Space wrap>
      <Typography.Title level={4}>{row.order_no}</Typography.Title>
      <Tag>{row.state === 'released' && row.stopped ? '已停供' : states.get(row.state)}</Tag>第 {row.version} 版 · {row.owner} · 供料点 {row.location}
      <Button size="small" onClick={done}>刷新原单</Button>
    </Space>
    <Typography.Text>
      {new Date(row.required_at).toLocaleString()} · {priorities.find(p => p.value === row.priority)?.label}
      {' · '}{custody.find(p => p.value === row.custody)?.label} · 责任人 {row.responsible}
    </Typography.Text>
    {row.note && <Typography.Text>{row.note}</Typography.Text>}
    <Table rowKey="product_id" dataSource={row.lines} size="small" pagination={false}
      columns={[{ title: '物料', dataIndex: 'sku' }, { title: '本次需求', dataIndex: 'qty' },
        { title: '单位', dataIndex: 'uom' }]} />
    <DocumentReview kind="production" id={id} eligible={row.state === 'draft'}>
      {draft && <OperationForm capabilityId={write} title="下达生产需求" buttonLabel="下达生产需求"
        base={{ action: 'release', ...scopeKey(row) }} fields={[]} onDone={done}
        description="确认工单、全部物料和交接责任。下达不会直接发料或确认消耗。" />}
    </DocumentReview>
    {row.state === 'released' && !row.stopped && can('production.write') && can('stock.read') && <Space wrap>
      <OperationForm capabilityId="CAP-PROD-004" title="预占或补足物料" buttonLabel="预占或补足物料"
        base={{ ...scopeKey(row), action: 'reserve' }} fields={[]} onDone={done}
        description="按本单未占用需求预占符合供料日期的库存。允许部分保障，请在提交后核对各物料实际占用与缺口。" />
      <OperationForm capabilityId="CAP-PROD-004" title="释放未执行占用" buttonLabel="释放未执行占用"
        base={{ ...scopeKey(row), action: 'release_claims' }} buttonProps={{ danger: true }}
        description="仅释放本单尚未执行的整单占用，工单仍为已下达。"
        fields={[{ name: 'reason', label: '释放原因', rules: required }]} onDone={done} />
    </Space>}
    {draft && <Space>
      <EditOrder row={row} done={done} />
      <OperationForm capabilityId={write} buttonLabel="取消草稿" title="取消生产需求" buttonProps={{ danger: true }}
        base={{ action: 'cancel', ...scopeKey(row) }} fields={[{ name: 'reason', label: '原因', rules: required }]}
        onDone={done} />
    </Space>}
    {['released', 'closed'].includes(row.state) && can('task.read') && can('stock.read') &&
      <FeedPanel order={row} done={done} />}
    {['released', 'closed'].includes(row.state) && can('stock.read') && can('inbound.read') &&
      <NoticePanel order={row} done={done} />}
    {row.state !== 'draft' && can('inbound.read') && can('task.read') && can('stock.read') &&
      <Settlement order={row} done={done} />}
    {analyse && !row.stopped && ['draft', 'released'].includes(row.state) && <Plan body={scopeKey(row)} />}
  </Space>;
}

export function ProductionPage() {
  const { scopeGeneration, scope } = useSession();
  usePageBusinessContext({ module: 'production', warehouseId: scope.warehouseId, ownerId: scope.ownerId });
  return <Page title="生产物流" breadcrumb={['仓储作业', '生产物流']} description="按工单核实需求、供料责任及物料缺口。">
    {scope.warehouseId ? <Orders key={scopeGeneration} /> : <Alert type="info" message="请先选择仓库。" />}
  </Page>;
}

function Orders() {
  const { scope, can } = useSession();
  const [selected, select] = useState<number>();
  const detail = useRef<ComponentRef<'div'>>(null);
  const refreshOrder = () => {
    // 下达或取消后，原按钮会移除。将焦点留在可继续用键盘操作的工单详情内。
    detail.current?.focus({ preventScroll: true });
    void query.reload();
  };
  const analyse = ['stock.read', 'production.read', 'inbound.read', 'outbound.read'].every(p => can(p));
  const query = useConsoleQuery(async (token, filters) =>
    (await invokeRead<Listing>(token, read, { ...filters, owner_id: scope.ownerId ?? undefined })).result);
  return <Card size="small" title="工单物料需求" extra={<Space>
    {analyse && <Simulation />}
    {can('production.write') && <EditOrder done={query.reload} />}
  </Space>}>
    <Space wrap style={{ marginBottom: 12 }}>
      <Input.Search placeholder="搜索工单号" allowClear onSearch={search => query.apply({ ...query.applied, search })} />
      <Select allowClear options={Array.from(states, ([value, label]) => ({ value, label }))}
        placeholder="全部状态" style={{ width: 140 }}
        onChange={state => query.apply({ ...query.applied, state })} />
      <ObjectPicker kind="product" ownerId={scope.ownerId} placeholder="按物料筛选"
        value={query.applied.product_id as number | null} style={{ width: 230 }}
        onChange={product => query.apply({ ...query.applied, product_id: product ?? undefined })} />
    </Space>
    {query.error && <Alert type="error" message={query.error} />}
    <Table<Production> loading={query.loading} rowKey="id" dataSource={query.rows.rows ?? []} size="small"
      pagination={{ total: query.total, current: query.page + 1, pageSize: query.pageSize,
        onChange: p => query.setPage(p - 1), showSizeChanger: false, showTotal: n => `共 ${n} 张` }}
      columns={[
        { title: '工单号', render: (_, row) => <Button type="link" onClick={() => select(row.id)}>{row.order_no}</Button> },
        { title: '货主', dataIndex: 'owner' }, { title: '供料点', dataIndex: 'location' },
        { title: '需求时刻', render: (_, row) => new Date(row.required_at).toLocaleString() },
        { title: '优先级', render: (_, row) => priorities.find(p => p.value === row.priority)?.label },
        { title: '状态', render: (_, row) => <Tag>{row.state === 'released' && row.stopped ? '已停供' : states.get(row.state)}</Tag> },
        { title: '责任人', dataIndex: 'responsible' },
      ]} />
    <Drawer title="工单需求与物料保障" width="min(1100px, 95vw)" open={!!selected} onClose={() => select(undefined)}>
      <div ref={detail} tabIndex={-1}>
        {selected && <ProductionDetail key={selected} id={selected} analyse={analyse} reload={refreshOrder} />}
      </div>
    </Drawer>
  </Card>;
}
