import { PartnerPicker, PartnerFact, partnerRef } from '../../components/console/PartnerPicker';
/**
 * Inbound console (P0006.3 §5.1).
 *
 * The screen separates three facts that are easy to conflate and expensive to confuse:
 * the **order** (demand), the **receipt** (physical arrival) and the **stock** (what posting
 * actually created). Each row shows the server's own numbers - expected, arrived, accepted,
 * unobstacked - and the legal operations are the capabilities whose preconditions match the row's
 * state, not a local state machine.
 */
import {
  Alert, Button, Card, Drawer, Form, Input, InputNumber, Select, Space, Table, Tabs, Tag,
  Typography,
} from 'antd';
import { useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { scannedSerials, suggestedReceipt } from './receiptFacts';
import { ArrivalBoard, PlanArrival } from './ArrivalBoard';
import { ShortClose } from './ShortClose';
import { DocumentReview } from '../approvals/DocumentReview';
import { Page } from '../../components/Page';
import { usePageBusinessContext } from '../../copilot/page-context';
import { StatusTag, documentLabel } from '../../components/StatusTag';
import { Quantity } from '../../components/Quantity';
import { DocumentWorkbench, StateFacts } from '../../components/console/DocumentWorkbench';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { OperationForm } from '../../components/console/OperationForm';
import { useConsoleQuery } from '../../components/console/useConsoleQuery';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { ApprovalAction } from '../../components/console/ApprovalAction';
import { useSubmission } from '../../api/submission';
import { useSession } from '../../app/session-context';
import {
  describeQty, loadInbound,
  type DocumentLine, type InboundOrderRow, type ReceiptRow,
} from '../../api/console';

// Receipt.kind follows its source order. A production receipt is not a picking task.
function inboundKind(value: string) {
  switch (value) {
    case 'supplier': return '供应商来货';
    case 'production': return '完工入库';
    case 'transfer': return '调拨入库';
    case 'return': return '退回入库';
    default: return '待核实';
  }
}

// The states the *service* actually moves through (`inbound_service._ORDER_TRANSITIONS`
// and `_RECEIPT_TRANSITIONS`). The screen filters by them; it does not invent its own.
const ORDER_STATES = ['draft', 'open', 'partially_received', 'received', 'closed', 'cancelled'];
const RECEIPT_STATES = ['expected', 'arrived', 'receiving', 'variance_pending', 'received',
  'closed', 'cancelled'];

function QtyCell({ rows }: { rows: { uom: string; qty: string }[] }) {
  if (!rows || rows.length === 0) return <Typography.Text type="secondary">—</Typography.Text>;
  return (
    <Space size={6} wrap>
      {rows.map((row) => <Quantity key={row.uom} value={row.qty} uom={row.uom} />)}
    </Space>
  );
}

export function InboundPage() {
  const { scopeGeneration } = useSession();
  return <InboundWork key={scopeGeneration} />;
}

function InboundWork() {
  const [linkedReceipt, setLinkedReceipt] = useState<number>();
  const [revision, setRevision] = useState(0);
  const { can, scope } = useSession();
  const [subject, setSubject] = useState<{ kind: 'inbound_order' | 'receipt'; label: string;
    state: string } | null>(null);
  usePageBusinessContext({
    module: 'inbound',
    warehouseId: scope.warehouseId,
    ownerId: scope.ownerId,
    subject: subject ? { kind: subject.kind, id: subject.label, label: subject.label,
      state: subject.state } : undefined,
  });
  const [params] = useSearchParams();
  const [tab, setTab] = useState(params.get('tab') === 'receipts' ? 'receipts' : 'orders');
  // Two state machines, two filters: `draft/open/received` says nothing about a receipt.
  const [sort,orderBy]=useState('latest');
  const [orderStates, setOrderStates] = useState<string[]>([]);
  const [receiptStates, setReceiptStates] = useState<string[]>([]);
  const [search, setSearch] = useState(params.get('search') ?? '');


  const query = useConsoleQuery(
    (token, filters) => loadInbound(token, { ...filters, order_sort:sort, owner_id: scope.ownerId, queue_limit: 1 }),
    { initial: { search: search || undefined }, pageSize: 25 },
  );
  const data = query.rows as { orders?: { rows: InboundOrderRow[]; total: number };
    receipts?: { rows: ReceiptRow[]; total: number } };

  const filters = (
    <Space wrap>
      <Input.Search
        allowClear
        value={search} placeholder="单据号 / 供应商参考"
        style={{ width: 240 }}
        onSearch={(value) => {
          setSearch(value);
          query.apply({
            order_status: orderStates.length ? orderStates : undefined,
            receipt_status: receiptStates.length ? receiptStates : undefined,
            search: value || undefined,
          });
        }}
        onChange={(event) => setSearch(event.target.value)}
      />
      <Space size={4} wrap>
        {(tab === 'orders' ? ORDER_STATES : RECEIPT_STATES).map((value) => {
          const active = tab === 'orders' ? orderStates : receiptStates;
          return (
            <Tag.CheckableTag
              key={value}
              checked={active.includes(value)}
              onChange={(checked) => {
                const next = checked ? [...active, value]
                  : active.filter((item) => item !== value);
                if (tab === 'orders') setOrderStates(next); else setReceiptStates(next);
                query.apply({
                  order_status: (tab === 'orders' ? next : orderStates).length
                    ? (tab === 'orders' ? next : orderStates) : undefined,
                  receipt_status: (tab === 'receipts' ? next : receiptStates).length
                    ? (tab === 'receipts' ? next : receiptStates) : undefined,
                  search: search.trim() || undefined,
                });
              }}
            >
              {documentLabel(value,'inbound')}
            </Tag.CheckableTag>
          );
        })}
      </Space>
    </Space>
  );

  return (
    <Page
      title="入库管理"
      breadcrumb={['仓储作业', '入库']}
      description="入库单是需求，收货单是实物到货，库存由过账产生：三者状态分别展示，互不替代。"
    >
      <Tabs
        activeKey={tab}
        onChange={value => { setSubject(null); setTab(value); }}
        items={[
          {
            key: 'orders',
            label: `入库单${data.orders?.total ? `（${data.orders.total}）` : ''}`,
            children: (
              <DocumentWorkbench<InboundOrderRow>
        view={{kind:'inbound',choices:ORDER_STATES,statuses:orderStates,sort,filters:query.applied,update:(states,order)=>{
          setOrderStates(states);orderBy(order);
          query.apply({...query.applied,order_sort:order,order_status:states.length?states:undefined});
        }}}
                title="入库单"
                description="已下发单据才能登记到货。数量按计量单位分别汇总，不做跨单位相加。"
                filters={filters}
                rows={data.orders?.rows ?? []}
                total={data.orders?.total ?? 0}
                loading={query.loading}
                error={query.error}
                page={query.page}
                pageSize={query.pageSize}
                onPage={query.setPage}
                onPageSize={query.setPageSize}
                rowKey={(row) => row.id}
                empty="没有符合条件的入库单"
                rowWarning={(row) => row.open_lines > 0 && row.state === 'partially_received'}
                extra={can('inbound.write') ? (
                  <CreateInboundOrder onDone={() => void query.reload()} />
                ) : null}
                columns={[
                  { title: '单号', dataIndex: 'order_no', width: 190,
                    render: (value: string) => <Typography.Text copyable>{value}</Typography.Text> },
                  { title: '状态', dataIndex: 'state', width: 130,
                    render: (value: string) => <StatusTag subject="inbound" state={value} /> },
                  { title: '货主', dataIndex: 'owner_code', width: 110 },
                  { title: '类型', dataIndex: 'kind', width: 110, render: inboundKind },
                  { title: '行数', dataIndex: 'line_count', width: 70 },
                  { title: '需求数量', dataIndex: 'expected_by_uom', width: 200,
                    render: (rows) => <QtyCell rows={rows} /> },
                  { title: '已收数量', dataIndex: 'received_by_uom', width: 200,
                    render: (rows) => <QtyCell rows={rows} /> },
                  { title: '未完成行', dataIndex: 'open_lines', width: 90 },
                  { title: '供应商', dataIndex: 'partner', width: 205, render: value => <PartnerFact value={value}/> },
                  { title: '供应商参考', dataIndex: 'supplier_ref', width: 150,
                    render: (value: string | null) => value ?? '—' },
                  { title: '创建时间', dataIndex: 'created_at', width: 170,
                    render: (value: string | null) => value?.replace('T', ' ').slice(0, 19) ?? '—' },
                ]}
                detailTitle={(row) => `入库单 ${row.order_no}`}
                onSelect={(row) => setSubject(row ? { kind: 'inbound_order',
                  label: row.order_no, state: row.state } : null)}
                detail={(row) => (
                  <OrderDetail key={row.id} id={row.id} onChanged={() => {
                    setRevision(previous => previous + 1);
                    void query.reload();
                  }} />
                )}
              />
            ),
          },
          {
            key: 'arrivals', label: '到货预约',
            children: <ArrivalBoard key={revision} changed={() => void query.reload()} openReceipt={setLinkedReceipt} />,
          },
          {
            key: 'receipts',
            label: `收货单${data.receipts?.total ? `（${data.receipts.total}）` : ''}`,
            children: (
              <DocumentWorkbench<ReceiptRow>
                title="收货单"
                description="到货包括本车验收、拒收和待判超收。原单待收按所有批次累计验收计算。待检库存须另行放行。"
                filters={filters}
                rows={data.receipts?.rows ?? []}
                total={data.receipts?.total ?? 0}
                loading={query.loading}
                error={query.error}
                page={query.page}
                pageSize={query.pageSize}
                onPage={query.setPage}
                onPageSize={query.setPageSize}
                rowKey={(row) => row.id}
                empty="没有符合条件的收货单"
                rowWarning={(row) => row.open_variances > 0}
                columns={[
                  { title: '收货单号', dataIndex: 'receipt_no', width: 190,
                    render: (value: string) => <Typography.Text copyable>{value}</Typography.Text> },
                  { title: '状态', dataIndex: 'state', width: 120,
                    render: (value: string) => <StatusTag state={value} /> },
                  { title: '货主', dataIndex: 'owner_code', width: 100 },
                  { title: '类型', dataIndex: 'kind', width: 110, render: inboundKind },
                  { title: '到货', dataIndex: 'arrived_by_uom', width: 180,
                    render: (rows) => <QtyCell rows={rows} /> },
                  { title: '已收货', dataIndex: 'accepted_by_uom', width: 180,
                    render: (rows) => <QtyCell rows={rows} /> },
                  { title: '待判行', width: 110,
                    render: (_: unknown, row: ReceiptRow) => row.lines
                      .filter((line) => Number(line.undecided_qty ?? 0) > 0).length },
                  { title: '待上架需求', dataIndex: 'pending_putaway', width: 110 },
                  { title: '未决差异', dataIndex: 'open_variances', width: 100,
                    render: (value: number) => value > 0 ? <Tag color="red">{value}</Tag> : '0' },
                  { title: '到货时间', dataIndex: 'arrived_at', width: 170,
                    render: (value: string | null) => value?.replace('T', ' ').slice(0, 19) ?? '—' },
                ]}
                detailTitle={(row) => `收货单 ${row.receipt_no}`}
                onSelect={(row) => setSubject(row ? { kind: 'receipt',
                  label: row.receipt_no, state: row.state } : null)}
                detail={(row) => (
                  <ReceiptDetail key={row.id} id={row.id} onChanged={() => void query.reload()} />
                )}
              />
            ),
          },
        ]}
      />
      <Drawer width={960} title="预约关联收货单" open={linkedReceipt !== undefined} destroyOnClose
        onClose={() => { setLinkedReceipt(undefined); setRevision(old => old + 1); }}>
        {linkedReceipt && <ReceiptDetail id={linkedReceipt} onChanged={() => void query.reload()} />}
      </Drawer>
    </Page>
  );
}

function CreateInboundOrder({ onDone }: { onDone: () => void }) {
  const { scope, session } = useSession();
  return (
    <OperationForm
      capabilityId="CAP-IN-006"
      title="新建入库单"
      buttonLabel="新建入库单"
      buttonProps={{ type: 'primary', size: 'small' }}
      description={`新建后为草稿；下发是独立的下一步，不会自动产生库存。仓库：${
        scope.warehouseId ?? '未选择（请在顶部选择仓库）'}`}
      fields={[
        { name: 'order_no', label: '入库单号', rules: [{ required: true, message: '需要单号' }] },
        { name: 'owner_id', label: '货主', rules: [{ required: true, message: '选择货主' }],
          render: () => <ObjectPicker kind="owner" /> },
        ...(session?.permissions.includes('masterdata.read') ? [{
          name: 'partner', label: '供应商（可选）',
          render: () => <PartnerPicker role="SUPPLIER" />,
        }] : []),
        { name: 'supplier_ref', label: '供应商参考（可选）' },
        { name: 'note', label: '备注（可选）' },
        {
          name: 'lines',
          label: '业务行',
          initialValue: [{ product_id: undefined, expected_qty: 1, uom: 'EA', lot_code: '' }],
          help: '物料来自主数据；单位必须与物料一致，数量支持小数。',
          render: () => <LinesEditor />,
        },
      ]}
      payload={(values) => ({
        order_no: values.order_no,
        owner_id: Number(values.owner_id),
        warehouse_id: scope.warehouseId ?? undefined,
        partner: partnerRef(values),
        supplier_ref: values.supplier_ref || undefined,
        note: values.note || undefined,
        lines: ((values.lines as Record<string, unknown>[]) ?? []).map((line) => ({
          product_id: Number(line.product_id),
          expected_qty: String(line.expected_qty),
          uom: line.uom || 'EA',
          min_remaining_days: line.min_remaining_days ?? undefined,
          lot_code: line.lot_code ? String(line.lot_code) : undefined,
        })),
      })}
      onDone={onDone}
    />
  );
}

/** One row = one demand line. `Form.List` is AntD's own list binding, not a hand-rolled engine. */
function LinesEditor() {
  const { scope } = useSession();
  return (
    <Form.List name="lines">
      {(fields, { add, remove }) => (
        <Space direction="vertical" style={{ width: '100%' }} size={6}>
          {fields.map((field) => (
            <Space key={field.key} wrap align="baseline">
              <Form.Item name={[field.name, 'product_id']}
                rules={[{ required: true, message: '选择物料' }]} noStyle>
                <ObjectPicker kind="product" ownerId={scope.ownerId} placeholder="物料" />
              </Form.Item>
              <Form.Item name={[field.name, 'expected_qty']}
                rules={[{ required: true, message: '数量' }]} noStyle>
                <InputNumber min={0.0001} step={1} placeholder="数量" style={{ width: 110 }} />
              </Form.Item>
              <Form.Item name={[field.name, 'uom']} noStyle initialValue="EA">
                <Input placeholder="单位" style={{ width: 90 }} />
              </Form.Item>
              <Form.Item name={[field.name, 'min_remaining_days']} noStyle>
                <InputNumber min={0} max={36500} precision={0} placeholder="最短剩余天数"
                  aria-label="最短剩余天数" style={{ width: 148 }} />
              </Form.Item>
              <Form.Item name={[field.name, 'lot_code']} noStyle>
                <Input placeholder="批次（可选）" style={{ width: 140 }} />
              </Form.Item>
              <Button size="small" danger type="link" onClick={() => remove(field.name)}>
                删除
              </Button>
            </Space>
          ))}
          <Button size="small" onClick={() => add({ expected_qty: 1, uom: 'EA', lot_code: '' })}>
            增加一行
          </Button>
        </Space>
      )}
    </Form.List>
  );
}

export function OrderDetail({ id, onChanged }: { id: number; onChanged: () => void }) {
  const { data, error, loading, reload } = useCapabilityRead<{ orders: { rows: InboundOrderRow[] } }>(
    'CAP-WEB-001', { inbound_order_id: id, limit: 1, queue_limit: 1 },
  );
  const row = data?.orders.rows[0];
  if (loading && !row) return <Typography.Text>正在读取入库单…</Typography.Text>;
  if (!row || row.id !== id || error) return <Alert type="warning" message={error ?? '入库单已不可用。'} />;
  return <OrderFacts row={row} onChanged={() => { void reload(); onChanged(); }} />;
}

function OrderFacts({ row, onChanged }: { row: InboundOrderRow; onChanged: () => void }) {
  const { can } = useSession();
  return (
    <>
      <StateFacts items={[
        { label: '单据状态', value: <StatusTag subject="inbound" state={row.state} /> },
        { label: '创建', value: row.created_at?.replace('T', ' ').slice(0, 19) },
        { label: '下发', value: row.dispatched_at?.replace('T', ' ').slice(0, 19) },
        { label: '货主', value: row.owner_code ?? row.owner_id },
        { label: '类型', value: inboundKind(row.kind) },
        { label: '备注', value: row.note },
      ]} />
      <Table
        size="small"
        rowKey="line_no"
        pagination={false}
        dataSource={row.lines}
        columns={[
          { title: '#', dataIndex: 'line_no', width: 50 },
          { title: '物料', width: 200,
            render: (_: unknown, line) => `${line.sku ?? line.product_id}` },
          { title: '批次', dataIndex: 'lot_code', width: 110,
            render: (value: string | null) => value ?? '—' },
          { title: '最短剩余效期', width: 126, dataIndex: 'min_remaining_days',
            render: days => days ? days + ' 天' : '未约定' },
          { title: '需求', width: 130,
            render: (_: unknown, line) => <Quantity value={line.expected_qty} uom={line.uom} /> },
          { title: '已收', width: 130,
            render: (_: unknown, line) => <Quantity value={line.received_qty} uom={line.uom} /> },
          { title: '状态', dataIndex: 'state', width: 110,
            render: (value: string) => <StatusTag subject="line" state={value} /> },
        ]}
      />
      <Space style={{ marginTop: 12 }} wrap>
        <DocumentReview key={row.id + row.state} kind="inbound" id={row.id} eligible={row.state === 'draft'}>
          {row.state === 'draft' && can('inbound.write') && (
          <OperationForm
            capabilityId="CAP-WEB-013"
            title={`下发送货单 ${row.order_no}`}
            buttonLabel="下发"
            buttonProps={{ type: 'primary', size: 'small' }}
            base={{ inbound_order_id: row.id }}
            fields={[]}
            description="下发只改变单据状态，不产生库存；到货登记随后才可进行。"
            onDone={onChanged}
          />
        )}
        </DocumentReview>
        <PlanArrival order={row} onDone={onChanged} />
        <ArrivalForm row={row} onDone={onChanged} />
        <PrintHint />
      </Space>
    </>
  );
}

function ArrivalForm({ row, onDone }: { row: InboundOrderRow; onDone: () => void }) {
  const { can } = useSession();
  if (!can('inbound.receive') || !['open', 'partially_received'].includes(row.state)) {
    return null;
  }
  return (
    <OperationForm
      capabilityId="CAP-IN-007"
      title={`登记到货（入库单 ${row.order_no}）`}
      buttonLabel="登记到货"
      buttonProps={{ size: 'small' }}
      base={{ inbound_order_id: row.id }}
      description="到货登记只证明实物到达月台；收货确认才写入库存。"
      fields={[
        { name: 'receipt_no', label: '收货单号',
          rules: [{ required: true, message: '需要收货单号' }] },
        { name: 'dock_location_id', label: '月台库位', rules: [{ required: true, message: '选择月台' }],
          render: () => <ObjectPicker kind="receiving_dock" warehouseId={row.warehouse_id}
            placeholder="月台库位" /> },
        { name: 'supplier_ref', label: '供应商参考（可选）' },
      ]}
      onDone={onDone}
    />
  );
}

function PrintHint() {
  return null;
}

function ReceiptDetail({ id, onChanged }: { id: number; onChanged: () => void }) {
  const { data, error, loading, reload } = useCapabilityRead<{ receipts: { rows: ReceiptRow[] } }>(
    'CAP-WEB-001', { receipt_id: id, limit: 1, queue_limit: 1 },
  );
  const selected = data?.receipts.rows[0];
  if (loading && !selected) return <Typography.Text>正在读取收货单…</Typography.Text>;
  if (!selected || selected.id !== id || error) return <Alert type="warning" message={error ?? '收货单已不可用。'} />;
  return <ReceiptFacts row={selected} onChanged={() => { void reload(); onChanged(); }} />;
}

function ReceiptFacts({ row, onChanged }: { row: ReceiptRow; onChanged: () => void }) {
  const { can } = useSession();
  const [showShort, setShowShort] = useState(false);
  const active = ['arrived', 'receiving', 'received', 'variance_pending'].includes(row.state);
  const closeable = active && !row.open_variances && can('inbound.receive');
  const outstanding = row.lines.some(line => Number(line.remaining_qty) > 0);
  const arrived = row.lines.some(line => Number(line.arrived_qty) > 0);
  return (
    <>
      <StateFacts items={[
        ...(row.lines[0]?.notice_no ? [{ label: '到货通知', value: row.lines[0].notice_no }] : []),
        { label: '收货状态', value: <StatusTag state={row.state} /> },
        { label: '入库单', value: row.order_no },
        { label: '货主', value: row.owner_code ?? '未知' },
        { label: '到货时间', value: row.arrived_at?.replace('T', ' ').slice(0, 19) },
        { label: '待上架需求', value: row.pending_putaway },
        { label: '未决差异', value: row.open_variances },
      ]} />
      <Table
        size="small"
        rowKey="line_no" scroll={{ x: 1620 }}
        pagination={false}
        dataSource={row.lines}
        columns={[
          { title: '#', dataIndex: 'line_no', width: 50 },
          { title: '物料', width: 180,
            render: (_: unknown, line) => `${line.sku ?? line.product_id}` },
          { title: '批次', dataIndex: 'lot_code', width: 100,
            render: (value: string | null) => value ?? '—' },
          { title: '需求', width: 110,
            render: (_: unknown, line) => <Quantity value={line.expected_qty} uom={line.uom} /> },
          { title: '最短剩余效期', width: 125, dataIndex: 'min_remaining_days',
            render: days => days ? days + ' 天' : '未约定' },
          { title: '本车计划', width: 110, render: (_, line) => line.planned_qty === undefined
            ? '无预约' : <Quantity value={line.planned_qty} uom={line.uom} /> },
          { title: '本车到货', width: 110,
            render: (_: unknown, line) => <Quantity value={line.arrived_qty} uom={line.uom} /> },
          { title: '本车验收', width: 110,
            render: (_: unknown, line) => <Quantity value={line.accepted_qty} uom={line.uom} /> },
          { title: '待判', render: (_, line) => <Quantity value={line.undecided_qty} uom={line.uom} /> },
          { title: '已拒收', render: (_, line) => <Quantity value={line.rejected_qty} uom={line.uom} /> },
          { title: '累计验收', render: (_, line) => <Quantity value={line.cumulative_qty} uom={line.uom} /> },
          { title: '原单待收', render: (_, line) => <Quantity value={line.remaining_qty} uom={line.uom} /> },
          { title: '待上架 / 已认领 / 已上架 / 已越库', width: 212, render: (_, line) => line.putaway ?
            <span>{line.putaway.pending} / {line.putaway.claimed} / {line.putaway.done} / {line.putaway.crossdocked ?? '0'} {line.uom}</span>
            : '历史实绩不足' },
          { title: '本批短收', render: (_, line) => <Quantity value={line.short_qty} uom={line.uom} /> },
          { title: '状态', dataIndex: 'state', width: 110,
            render: (value: string) => <StatusTag subject="line" state={value} /> },
          {
            title: '操作',
            width: 110, fixed: 'right',
            render: (_: unknown, line) => active && row.state !== 'received' ? <Space direction="vertical" size={0}>
              {line.batch_tracked && can('masterdata.write') && <RegisterLot line={line} />}
              {can('inbound.receive') && <ConfirmLineForm row={row} line={line} onDone={onChanged} />}
            </Space> : null,
          },
        ]}
      />
      <Space style={{ marginTop: 8 }} wrap>
        <Link to="/inbound/putaway"><Button size="small" type="link">查看待上架队列</Button></Link>
        <Link to={`/inventory?location_id=${row.dock_location_id ?? ''}`}>
          <Button size="small" type="link">查看收货库位库存</Button>
        </Link>
        <Link to={`/reports`}><Button size="small" type="link">库存流水追溯</Button></Link>
      </Space>

      <Space style={{ marginTop: 12 }} wrap>
        {closeable && (!outstanding || arrived) && (
          <OperationForm capabilityId="CAP-WEB-011" title={outstanding ? '结束本批收货' : '正常关闭收货单'}
            buttonLabel={outstanding ? '结束本批，继续到货' : '正常关闭'}
            base={{ receipt_id: row.id, finish_batch: outstanding }}
            description={outstanding ? '保留原单待收数量，后续车辆请另行登记。' : '原单已收足，关闭本次收货，不改变库存。'}
            fields={[{ name: 'note', label: '关闭说明（可选）' }]} onDone={onChanged} />
        )}
        {closeable && outstanding && (
          <Button onClick={() => setShowShort(!showShort)}>{showShort ? '收起核对' : '核对短收及申请'}</Button>
        )}
        {row.open_variances > 0 && <Alert type="warning" message="请先处理待判超收，再结束收货。" />}
      </Space>
      {showShort && closeable && outstanding && <ShortClose receiptId={row.id} changed={onChanged} />}
      <VarianceList key={row.state + row.open_variances} receiptId={row.id} onChanged={onChanged} />
    </>
  );
}

function RegisterLot({ line }: { line: DocumentLine }) {
  return <OperationForm capabilityId="CAP-MD-011" clearOnClose title="登记新批次"
    base={{ action: 'create_lot', product_id: line.product_id }}
    buttonLabel="登记批次" buttonProps={{ type: 'link', size: 'small' }}
    description={`物料 ${line.sku}。仅首次登记，已有批次直接扫描收货。登记后仍需确认实收。`}
    fields={[
      { name: 'code', label: '批次编码', initialValue: line.lot_code ?? undefined,
        rules: [{ required: true }], render: () => <Input maxLength={64} disabled={!!line.lot_code} /> },
      { name: 'supplier_lot', label: '供应商批次', render: () => <Input maxLength={64} /> },
      { name: 'manufactured_on', label: '生产日期', render: () => <Input type="date" /> },
      { name: 'expiry_date', label: '有效期截止日', render: () => <Input type="date" />,
        help: '按仓库当地日历，截止日当天有效。无确切日期时留空。' },
    ]} payload={values => Object.fromEntries(Object.entries(values).filter(([, value]) => value))} />;
}

function ConfirmLineForm({ row, line, onDone }:
{ row: ReceiptRow; line: DocumentLine; onDone: () => void }) {
  const lineNo = line.line_no;
  const receiptId = row.id;
  const qty = suggestedReceipt(line.suggested_receipt ?? line.remaining_qty);
  return (
    <OperationForm
      capabilityId="CAP-IN-008"
      clearOnClose
      title={`收货确认（第 ${lineNo} 行）`}
      buttonLabel="收货确认"
      buttonProps={{ size: 'small', type: 'link' }}
      base={{ receipt_id: receiptId, line_no: lineNo }}
      description={(line.min_remaining_days ? `剩余效期至少 ${line.min_remaining_days} 天，请先确认批次档案。 ` : '')
        + '请核对本次实收，超过原单待收的实物须单独裁决。批次或载具不同请分次确认。'}
      fields={[
        { name: 'qty', label: '本次收货数量', initialValue: qty,
          rules: [{ required: true, message: '需要数量' }] },
        { name: 'quality_status', label: '质量状态', initialValue: line.inspection_required ? 'QUARANTINE' : 'AVAILABLE',
          render: () => (
            <select className="ant-input">
              {!line.inspection_required && <option value="AVAILABLE">可用</option>}
              <option value="QUARANTINE">待检</option>
            </select>
          ) },
        { name: 'lot_code', label: line.batch_tracked ? '批次' : '批次（可选）',
          initialValue: line.lot_code ?? undefined, rules: [{ required: line.batch_tracked, message: '请扫描批次' }] },
        { name: 'hu_id', label: '收货载具（散件留空）',
          render: () => <ObjectPicker kind="hu" warehouseId={row.warehouse_id} ownerId={row.owner_id} /> },
        ...(line.serial_controlled ? [{ name: 'serials', label: '逐件序列号（每行一个）',
          render: () => <Input.TextArea rows={4} />, rules: [{ required: true, message: '请逐件扫描' }] }] : []),
      ]}
      payload={(values) => ({
        qty: String(values.qty),
        quality_status: values.quality_status,
        lot_code: values.lot_code || undefined,
        serials: scannedSerials(values.serials),
        hu_allocations: [{ qty: String(values.qty), hu_id: values.hu_id || undefined,
          lot_code: values.lot_code || undefined }],
      })}
      onDone={onDone}
    />
  );
}

function VarianceDecision({ variance, onChanged }:
{ variance: Record<string, unknown>; onChanged: () => void }) {
  const { write } = useSubmission();
  const { can } = useSession();
  const [feedback, setFeedback] = useState('');
  const varianceId = Number(variance.id);
  if (variance.state !== 'open') {
    return <Typography.Text type="secondary">已处理</Typography.Text>;
  }
  // Over-receipt is a high-risk decision: the acceptance is approved by somebody else, then
  // executed here. The approval is bound to this variance id, so it cannot be reused elsewhere.
  if (String(variance.kind) === 'over_receipt') {
    return (
      <Space direction="vertical">
      {can('inbound.decide') && <OperationForm capabilityId="CAP-IN-010" title="拒收超出部分" buttonLabel="拒收超出部分"
        base={{ variance_id: varianceId, reason_code: 'excess_refused' }}
        fields={[{ name: 'note', label: '拒收依据', rules: [{ required: true, message: '请填写拒收依据' }] }]}
        onDone={onChanged} />}
      {can('inbound.decide.over_receipt') && <ApprovalAction
        capabilityId="CAP-IN-011"
        payload={{ variance_id: varianceId, reason: '现场核实超出部分，申请接受',
          note: String(variance.note ?? '') }}
        label="申请超收审批"
        executeLabel="批准后接受超收"
        onExecute={async (approvalToken, approved) => {
          const outcome = await write('CAP-IN-011', approved, { approvalToken });
          if (outcome.kind === 'done') onChanged();
          else setFeedback(outcome.kind === 'refused' ? outcome.record.message ?? '请重新核实差异。' : '请查询待确认提交。');
        }}
      />}
      {feedback && <Alert type="warning" message={feedback} />}
      </Space>
    );
  }
  return (
    <OperationForm
      capabilityId="CAP-IN-010"
      title={`裁决差异 #${varianceId}`}
      buttonLabel="裁决"
      buttonProps={{ size: 'small', type: 'link' }}
      base={{ variance_id: varianceId }}
      fields={[
        { name: 'reason_code', label: '差异原因', rules: [{ required: true, message: '请选择原因' }],
          render: () => <Select options={[
            {value:'supplier_short',label:'供货不足'}, {value:'transit_damage',label:'运输损坏'},
            {value:'quantity_error',label:'数量不符'}, {value:'quality_rejected',label:'质量拒收'},
            {value:'other',label:'其他（请在说明中补充）'},
          ]}/> },
        { name: 'note', label: '说明（可选）' },
      ]}
      onDone={onChanged}
    />
  );
}

function VarianceList({ receiptId, onChanged }: { receiptId: number; onChanged: () => void }) {
  const { data, error, reload } = useCapabilityRead<Record<string, unknown>[]>(
    'CAP-IN-009', { receipt_id: receiptId },
    (result) => ((result as { variances?: Record<string, unknown>[] }).variances ?? []),
  );
  if (error) {
    return <Alert type="warning" showIcon message={`无法读取差异：${error}`} style={{ width: '100%' }} />;
  }
  if (!data || data.length === 0) {
    return <Typography.Text type="secondary" style={{ fontSize: 12 }}>没有收货差异</Typography.Text>;
  }
  return (
    <Card size="small" title="收货差异" style={{ width: '100%', marginTop: 8 }}>
      <Table
        size="small"
        rowKey={(row) => String(row.id)}
        pagination={false}
        dataSource={data}
        columns={[
          { title: '类型', dataIndex: 'kind', width: 110,
            render: (value: string) => value === 'short_receipt' ? '短收' : '超收' },
          { title: '数量', dataIndex: 'qty', width: 100 },
          { title: '单位', dataIndex: 'uom', width: 80 },
          { title: '状态', dataIndex: 'state', width: 110,
            render: (value: string) => <StatusTag subject="variance" state={value} /> },
          { title: '批次', dataIndex: 'lot_code', width: 110 },
          { title: '经办或审批人', dataIndex: 'decided_by', width: 130 },
          { title: '说明', dataIndex: 'note' },
          { title: '处置', width: 240, render: (_: unknown, row) => (
            <VarianceDecision variance={row} onChanged={() => { void reload(); onChanged(); }} />
          ) },
        ]}
      />
    </Card>
  );
}

export function describeInboundProgress(row: InboundOrderRow): string {
  return `${describeQty(row.received_by_uom)} / ${describeQty(row.expected_by_uom)}`;
}
