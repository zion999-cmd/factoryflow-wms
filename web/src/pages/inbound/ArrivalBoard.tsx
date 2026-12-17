import { Alert, Button, Input, InputNumber, Select, Space, Table, Tag, Typography } from 'antd';
import { useState } from 'react';
import { invokeRead } from '../../api/commands';
import { type ConsolePage, type InboundOrderRow } from '../../api/console';
import { useSession } from '../../app/session-context';
import { DocumentWorkbench, StateFacts } from '../../components/console/DocumentWorkbench';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { OperationForm, type OperationField } from '../../components/console/OperationForm';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { useConsoleQuery } from '../../components/console/useConsoleQuery';
import { localDateTime, noticePlan } from './arrivalFacts';

const states = { expected: '已预告', scheduled: '已预约', arrived: '已到场', cancelled: '已撤销' };
const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
const show = (value?: string | null) => value ? localDateTime(value).replace('T', ' ') : '—';
type PlanLine = {
  line_no: number; sku: string | null; uom: string; lot_code?: string | null; planned_qty: string;
  remaining_qty?: string; arrived_qty?: string | null; accepted_qty?: string | null;
};
type Notice = {
  notice_id: number; version: number; notice_no: string; state: keyof typeof states;
  warehouse_id: number; warehouse_code: string; owner_code: string; inbound_order_id: number;
  order_no: string; supplier_ref: string | null; expected_at: string; initial_expected_at: string;
  window_end: string | null; dock_id: number | null; dock_code: string | null; receipt_no: string | null;
  receipt_id: number | null; arrived_at: string | null; late: boolean | null; overdue: boolean;
  created_by: string; changed_by: string; reason: string | null; lines: PlanLine[];
};
const required = [{ required: true, message: '此项必填' }];
const reason = { name: 'reason', label: '变更原因', rules: required,
  render: () => <Input maxLength={200} /> };
const version = (row: Notice) => ({ notice_id: row.notice_id, version: row.version,
  inbound_order_id: row.inbound_order_id });

export function PlanArrival({ order, notice, onDone }: {
  order?: InboundOrderRow; notice?: Notice; onDone: () => void;
}) {
  const { can } = useSession();
  if (!can('inbound.receive') || (order && !['open', 'partially_received'].includes(order.state))) return null;
  const lines: PlanLine[] = notice?.lines ?? (order?.lines ?? []).filter(line =>
    ['open', 'partial'].includes(line.state)).map(line => ({ ...line, planned_qty: '0' }));
  const fields: OperationField[] = [
    ...(notice ? [] : [{ name: 'notice_no', label: '到货通知号', rules: required,
      render: () => <Input maxLength={64} /> }]),
    { name: 'expected_at', label: '预计到达时间', rules: required,
      initialValue: localDateTime(notice?.expected_at), render: () => <Input type="datetime-local" /> },
    { name: 'dock_id', label: '预约月台', initialValue: notice?.dock_id,
      render: () => <ObjectPicker kind="receiving_dock" warehouseId={order?.warehouse_id ?? notice?.warehouse_id}
        currentObject={notice?.dock_id && notice.dock_code ? { id: notice.dock_id, code: notice.dock_code } : undefined}
        placeholder="选填，按月台编码搜索" /> },
    { name: 'window_end', label: '预约结束时间', initialValue: localDateTime(notice?.window_end),
      render: () => <Input type="datetime-local" /> },
    ...lines.map(line => ({
      name: 'qty_' + line.line_no, label: ['本车数量 第 ' + line.line_no + ' 行', line.sku,
        line.lot_code, line.uom].filter(Boolean).join(' · '), initialValue: line.planned_qty,
      render: () => <InputNumber min="0" stringMode style={{ width: '100%' }} />,
    })),
    ...(notice ? [reason] : [{ name: 'supplier_ref', label: '供应商参考', initialValue: order?.supplier_ref,
      render: () => <Input maxLength={120} /> }]),
  ];
  return <OperationForm clearOnClose capabilityId="CAP-IN-014" title={notice ? '调整到货计划' : '新建到货通知'}
    buttonLabel={notice ? '调整计划' : '新建到货通知'} buttonProps={{ size: 'small' }} fields={fields}
    description={'按 ' + zone + ' 时区填写。预约时同时选择月台和结束时间，留空则仅预告。数量为零的行本车不送。'}
    base={notice ? { ...version(notice), action: 'revise' } : { inbound_order_id: order?.id, action: 'create' }}
    payload={values => ({ ...noticePlan(values, lines), ...(notice ? { reason: values.reason } : {
      notice_no: values.notice_no, supplier_ref: values.supplier_ref || undefined }) })} onDone={onDone} />;
}

function ArrivalDetail({ id, refresh, openReceipt }: {
  id: number; refresh: () => void; openReceipt: (id: number) => void;
}) {
  const { can } = useSession();
  const { data, loading, error, reload } = useCapabilityRead<ConsolePage<Notice>>('CAP-IN-015', { notice_id: id });
  const row = data?.rows[0];
  if (loading && !row) return <Typography.Text>正在核对通知…</Typography.Text>;
  if (!row || row.notice_id !== id || error) return <Alert type="warning" message={error ?? '通知已不可用。'} />;
  const done = () => { void reload(); refresh(); };
  const active = can('inbound.receive') && ['expected', 'scheduled'].includes(row.state);
  return <Space direction="vertical" style={{ width: '100%' }} size="middle">
    <StateFacts items={[
      { label: '入库单', value: row.order_no }, { label: '供应商参考', value: row.supplier_ref ?? '—' },
      { label: '状态', value: states[row.state] }, { label: '最初预计', value: show(row.initial_expected_at) },
      { label: '预计到达', value: show(row.expected_at) }, { label: '接收月台', value: row.dock_code ?? '未预约' },
      { label: '预约结束', value: show(row.window_end) }, { label: '实际签到', value: show(row.arrived_at) },
      { label: '最近经办人', value: row.changed_by }, { label: '变更原因', value: row.reason ?? '—' },
    ]} />
    <Table size="small" rowKey="line_no" pagination={false} dataSource={row.lines} columns={[
      { title: '行号', dataIndex: 'line_no' }, { title: '物料', dataIndex: 'sku' },
      { title: '批次', dataIndex: 'lot_code' }, { title: '单位', dataIndex: 'uom' },
      { title: '本车计划', dataIndex: 'planned_qty' }, { title: '实际到货', dataIndex: 'arrived_qty',
        render: value => value ?? '—' },
      { title: '本车验收', dataIndex: 'accepted_qty', render: value => value ?? '—' },
      { title: '原单待收', dataIndex: 'remaining_qty' },
    ]} />
    {active && !loading && <Space wrap key={row.version}>
      <PlanArrival notice={row} onDone={done} />
      {row.state === 'scheduled' && <OperationForm capabilityId="CAP-IN-014" title="预约车辆到达"
        buttonLabel="登记实到" buttonProps={{ type: 'primary', size: 'small' }}
        description={'请核实车辆已抵达 ' + row.dock_code + '，登记后请按实物确认收货。'}
        base={{ ...version(row), action: 'arrive' }} fields={[{ name: 'receipt_no', label: '实到收货单号',
          rules: required, render: () => <Input maxLength={64} /> }]} onDone={done} />}
      <OperationForm capabilityId="CAP-IN-014" title="撤销到货通知" buttonLabel="撤销通知"
        buttonProps={{ danger: true, size: 'small' }} base={{ ...version(row), action: 'cancel' }}
        fields={[reason]} onDone={done} />
    </Space>}
    {row.receipt_id && <Button onClick={() => openReceipt(row.receipt_id!)}>查看收货单 {row.receipt_no}</Button>}
  </Space>;
}

export function ArrivalBoard({ changed, openReceipt }: { changed: () => void; openReceipt: (id: number) => void }) {
  const { scope } = useSession();
  const [search, setSearch] = useState('');
  const [state, setState] = useState<string>();
  const query = useConsoleQuery(async (token, filters) =>
    (await invokeRead<ConsolePage<Notice>>(token, 'CAP-IN-015',
      { ...filters, owner_id: scope.ownerId ?? undefined })).result);
  return <DocumentWorkbench<Notice> title="到货预约" description={'时间按 ' + zone + ' 显示。点开通知核实实到、调整时段或撤销。'}
    rows={query.rows.rows ?? []} total={query.total} loading={query.loading} error={query.error}
    page={query.page + 1} pageSize={query.pageSize} onPage={page => query.setPage(page - 1)}
    onPageSize={query.setPageSize} rowKey={row => row.notice_id} rowWarning={row => row.overdue}
    filters={<Space wrap>
      <Input.Search placeholder="通知号、入库单、月台、供应商参考或收货单" allowClear maxLength={120}
        style={{ width: 360 }} onSearch={value => { setSearch(value); query.apply({ search: value, state }); }} />
      <Select allowClear placeholder="全部状态" style={{ width: 140 }} value={state}
        options={Object.entries(states).map(([value, label]) => ({ value, label }))}
        onChange={value => { setState(value); query.apply({ state: value, search }); }} />
      <Button onClick={() => void query.reload()}>刷新</Button>
    </Space>}
    columns={[
      { title: '通知号', dataIndex: 'notice_no' }, { title: '入库单', dataIndex: 'order_no' },
      { title: '状态', render: (_, row) => <Space>{states[row.state]}
        {row.overdue && <Tag color="red">到期未到</Tag>}{row.late && <Tag color="orange">迟到</Tag>}</Space> },
      { title: '仓库', dataIndex: 'warehouse_code' }, { title: '货主', dataIndex: 'owner_code' },
      { title: '月台', dataIndex: 'dock_code', render: value => value ?? '未预约' },
      { title: '预计到达', dataIndex: 'expected_at', render: show },
      { title: '时段结束', dataIndex: 'window_end', render: show },
      { title: '实际签到', dataIndex: 'arrived_at', render: show },
      { title: '收货单', dataIndex: 'receipt_no', render: value => value ?? '—' },
    ]} detailTitle={row => '到货通知 ' + row.notice_no}
    detail={row => <ArrivalDetail key={row.notice_id} id={row.notice_id} openReceipt={openReceipt}
      refresh={() => { void query.reload(); changed(); }} />} />;
}
