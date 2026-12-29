import { PartnerPicker, PartnerFact, partnerRef } from '../../components/console/PartnerPicker';
/**
 * Outbound console (P0006.3 §7).
 *
 * The five steps are five different business facts and the screen shows them as five columns of
 * numbers: demand, allocated, reserved-and-picked, staged/packed, shipped. A step is only offered
 * when the server's own state allows it, and no column is ever computed by subtracting in the
 * browser - the numbers come from the server's lines.
 */
import type { Dayjs } from 'dayjs';
import { CheckTrace, DispatchOperations } from './DispatchOperations';
import { Disposition } from './Disposition';
import { Fulfilment, priorities } from './Fulfilment';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { Alert, Button, Card, DatePicker, Drawer, Select, Form, Input, InputNumber, Space, Table, Tabs, Tag, Typography } from 'antd';
import { Link, useSearchParams } from 'react-router-dom';
import { useState } from 'react';
import { DocumentReview } from '../approvals/DocumentReview';
import { Page } from '../../components/Page';
import { usePageBusinessContext } from '../../copilot/page-context';
import { StatusTag, documentLabel } from '../../components/StatusTag';
import { Quantity } from '../../components/Quantity';
import { DocumentWorkbench, StateFacts } from '../../components/console/DocumentWorkbench';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { OperationForm } from '../../components/console/OperationForm';
import { useConsoleQuery } from '../../components/console/useConsoleQuery';
import { useSession } from '../../app/session-context';
import { describeQty, loadOutbound, loadTasks, type DocumentLine, type OutboundOrderRow } from '../../api/console';
import { TaskLines, TaskOperations } from '../inbound/PutawayPage';
import { PackingUnits } from './PackingUnits';

// `outbound_service` states: open → (partially_)allocated → picking → staged → shipped.
const STATES = ['open', 'allocated', 'partially_allocated', 'picking', 'staged', 'shipped',
  'partially_shipped', 'closed', 'cancelled'];

function QtyCell({ rows }: { rows: { uom: string; qty: string }[] }) {
  if (!rows || rows.length === 0) return <Typography.Text type="secondary">—</Typography.Text>;
  return <span>{describeQty(rows)}</span>;
}

export function OriginalOrder({ id, close, refresh }: { id: number; close: () => void; refresh: () => void }) {
  const { scope } = useSession();
  const { data, loading, error, reload } = useCapabilityRead<{ rows: OutboundOrderRow[] }>('CAP-WEB-002', {
    order_id: id, warehouse_id: scope.warehouseId ?? undefined, owner_id: scope.ownerId ?? undefined,
  });
  const row = data?.rows.find(order => order.id === id);
  return <Drawer open width={960} title={row ? '出库单 ' + row.order_no : '出库单'} onClose={close}>
    {error && <Alert type="error" message={error} />}
    {loading && '正在核实原单'}
    {!loading && data && !row && <Alert type="warning" message="当前范围内没有该单据，请刷新履约列表。" />}
    {row && <OutboundDetail row={row} onChanged={() => { void reload(); refresh(); }} />}
  </Drawer>;
}

export function OutboundPage() {
  const { scopeGeneration, can } = useSession();
  const [tab, setTab] = useState(() => can('outbound.read') && new URLSearchParams(window.location.search).get('view')==='fulfilment' ? 'fulfilment' : 'orders');
  return (
    <Page
      title="出库管理"
      breadcrumb={['仓储作业', '出库']}
      description="分配与预占是两种不同的业务事实：分配表示选定了库存，预占才表示这批库存被锁定。"
    >
      <Tabs
        activeKey={tab}
        onChange={setTab}
        items={[
          { key: 'orders', label: '出库单', children: <OutboundOrders key={scopeGeneration} /> },
          { key: 'pick', label: '拣货任务', children: <PickTasks /> },
          ...(can('outbound.read') ? [{ key: 'fulfilment', label: '履约与积压',
            children: tab === 'fulfilment' && <Fulfilment states={STATES} key={scopeGeneration} detail={(id, close, refresh) =>
              <OriginalOrder key={id} id={id} close={close} refresh={refresh} />} /> }] : []),
        ]}
      />
    </Page>
  );
}

function OutboundOrders() {
  const { can, scope } = useSession();
  const [subject, setSubject] = useState<{ label: string; state: string } | null>(null);
  usePageBusinessContext({
    module: 'outbound',
    warehouseId: scope.warehouseId,
    ownerId: scope.ownerId,
    subject: subject ? { kind: 'outbound_order', id: subject.label, label: subject.label,
      state: subject.state } : undefined,
  });
  const [sort,orderBy]=useState('latest');
  const [state, setState] = useState<string[]>([]);
  const [params] = useSearchParams();
  const [search, setSearch] = useState(params.get('search') ?? '');
  const query = useConsoleQuery((token, filters) => loadOutbound(token, { ...filters, order_sort:sort, owner_id: scope.ownerId }),
    { initial: { search: search || undefined }, pageSize: 25 });
  const data = query.rows as { rows?: OutboundOrderRow[] };
  const rows = data.rows ?? [];

  return (
    <DocumentWorkbench<OutboundOrderRow>
        view={{kind:'outbound',choices:STATES,statuses:state,sort,filters:query.applied,update:(states,order)=>{
          setState(states);orderBy(order);
          query.apply({...query.applied,order_sort:order,status:states.length?states:undefined});
        }}}
      title="出库单"
      description="只有发运过账才会减少全仓在手库存；暂存中的库存不能再被其他单据分配。"
      filters={(
        <Space wrap>
          <Input.Search size="small" allowClear placeholder="单号 / 客户参考" style={{ width: 230 }}
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            onSearch={(value) => query.apply({ search: value || undefined,
              status: state.length ? state : undefined })} />
          <Space size={4} wrap>
            {STATES.map((value) => (
              <Tag.CheckableTag key={value} checked={state.includes(value)}
                onChange={(checked) => {
                  const next = checked ? [...state, value] : state.filter((item) => item !== value);
                  setState(next);
                  query.apply({ status: next.length ? next : undefined,
                    search: search || undefined });
                }}>
                {documentLabel(value,'outbound')}
              </Tag.CheckableTag>
            ))}
          </Space>
        </Space>
      )}
      rows={rows}
      total={query.total}
      loading={query.loading}
      error={query.error}
      page={query.page}
      pageSize={query.pageSize}
      onPage={query.setPage}
      onPageSize={query.setPageSize}
      rowKey={(row) => row.id}
      empty="没有符合条件的出库单"
      extra={(
        <Space>
          {can('outbound.write') && <CreateOutbound onDone={() => void query.reload()} />}
          <Button size="small" onClick={() => void query.reload()}>刷新</Button>
        </Space>
      )}
      columns={[
        { title: '单号', dataIndex: 'order_no', width: 180 },
        { title: '状态', dataIndex: 'state', width: 130,
          render: (value: string) => <StatusTag subject="outbound" state={value} /> },
        { title: '货主', dataIndex: 'owner_code', width: 100 },
        { title: '客户', dataIndex: 'partner', width: 205, render: value => <PartnerFact value={value}/> },
        { title: '客户参考', dataIndex: 'customer_ref', width: 130,
          render: (value: string | null) => value ?? '—' },
        { title: '需求', dataIndex: 'demand_by_uom', width: 140,
          render: (rows2) => <QtyCell rows={rows2} /> },
        { title: '已分配', dataIndex: 'allocated_by_uom', width: 140,
          render: (rows2) => <QtyCell rows={rows2} /> },
        { title: '已拣', dataIndex: 'picked_by_uom', width: 140,
          render: (rows2) => <QtyCell rows={rows2} /> },
        { title: '已发运', dataIndex: 'shipped_by_uom', width: 140,
          render: (rows2) => <QtyCell rows={rows2} /> },
        { title: '待分配', dataIndex: 'short_by_uom', width: 120,
          render: (rows2) => <QtyCell rows={rows2} /> },
        { title: '暂存位', dataIndex: 'staging_code', width: 130,
          render: (value: string | null) => value ?? '—' },
      ]}
      detailTitle={(row) => `出库单 ${row.order_no}`}
      onSelect={(row) => setSubject(row ? { label: row.order_no, state: row.state } : null)}
      detail={(row) => <OutboundDetail row={row} onChanged={() => void query.reload()} />}
    />
  );
}

function CreateOutbound({ onDone }: { onDone: () => void }) {
  const { scope, session } = useSession();
  return (
    <OperationForm
      capabilityId="CAP-OUT-001"
      title="新建出库单"
      buttonLabel="新建出库单"
      buttonProps={{ type: 'primary', size: 'small' }}
      description="创建不会分配库存；分配与预占是后续独立动作。"
      fields={[
        { name: 'order_no', label: '出库单号', rules: [{ required: true, message: '需要单号' }] },
        { name: 'owner_id', label: '货主', rules: [{ required: true, message: '选择货主' }],
          render: () => <ObjectPicker kind="owner" /> },
        { name: 'staging_location_id', label: '暂存位',
          render: () => <ObjectPicker kind="location" placeholder="暂存库位" /> },
        ...(session?.permissions.includes('masterdata.read') ? [{
          name: 'partner', label: '客户（可选）',
          render: () => <PartnerPicker role="CUSTOMER" />,
        }] : []),
        { name: 'customer_ref', label: '客户参考（可选）' },
        { name: 'lines', label: '需求行',
          initialValue: [{ product_id: undefined, qty: 1, lot_code: '' }],
          help: '数量使用所选物料的基本单位，可指定批次。',
          render: () => <OutboundLinesEditor /> },
        { name: 'priority', label: '优先级', initialValue: 'normal',
          render: () => <Select options={priorities} /> },
        { name: 'dispatch_mode', label: '发运要求', initialValue: 'direct',
          rules: [{ required: true, message: '请确认发运要求' }],
          render: () => <Select options={[{ value: 'direct', label: '直接发运' },
            { value: 'checked', label: '逐行复核装车' }]} /> },
        { name: 'promised_at', label: '承诺发运时间（本地时间，可选）',
          render: () => <DatePicker showTime placeholder="未约定" /> },
      ]}
      payload={(values) => ({
        order_no: values.order_no,
        owner_id: values.owner_id,
        warehouse_id: scope.warehouseId ?? undefined,
        staging_location_id: values.staging_location_id || undefined,
        partner: partnerRef(values),
        customer_ref: values.customer_ref || undefined,
        priority: values.priority, dispatch_mode: values.dispatch_mode,
        promised_at: (values.promised_at as Dayjs | undefined)?.toISOString(),
        lines: ((values.lines as Record<string, unknown>[]) ?? []).map((line) => ({
          product_id: line.product_id,
          qty: String(line.qty),
          min_remaining_days: line.min_remaining_days ?? undefined,
          lot_code: String(line.lot_code ?? '').trim() || undefined,
        })),
      })}
      onDone={onDone}
    />
  );
}

/** Demand lines: AntD's own list binding, one row per requested product. */
function OutboundLinesEditor() {
  const form = Form.useFormInstance();
  const owner = Form.useWatch('owner_id', form);
  return (
    <Form.List name="lines">
      {(fields, { add, remove }) => (
        <Space direction="vertical" style={{ width: '100%' }} size={6}>
          {fields.map((field) => (
            <Space key={field.key} wrap align="baseline">
              <Form.Item name={[field.name, 'product_id']}
                rules={[{ required: true, message: '选择物料' }]} noStyle>
                <ObjectPicker kind="product" ownerId={owner} placeholder="物料" disabled={!owner}
                  onChange={(_, product) => form.setFieldValue(['lines', field.name, 'uom'], product?.uom)} />
              </Form.Item>
              <Form.Item name={[field.name, 'qty']}
                rules={[{ required: true, message: '数量' }]} noStyle>
                <InputNumber min={0.0001} step={1} placeholder="数量" style={{ width: 110 }} />
              </Form.Item>
              <Form.Item name={[field.name, 'uom']} noStyle>
                <Input readOnly placeholder="基本单位" style={{ width: 90 }} />
              </Form.Item>
              <Form.Item name={[field.name, 'min_remaining_days']} noStyle>
                <InputNumber min={0} max={36500} precision={0} placeholder="最短剩余天数"
                  aria-label="最短剩余天数" style={{ width: 148 }} />
              </Form.Item>
              <Form.Item name={[field.name, 'lot_code']} noStyle>
                <Input placeholder="批次（可选）" style={{ width: 130 }} />
              </Form.Item>
              <Button size="small" danger type="link" onClick={() => remove(field.name)}>
                删除
              </Button>
            </Space>
          ))}
          <Button size="small" onClick={() => add({ qty: 1, lot_code: '' })}>
            增加一行
          </Button>
        </Space>
      )}
    </Form.List>
  );
}

function OutboundDetail({ row, onChanged }: { row: OutboundOrderRow; onChanged: () => void }) {
  const { scope, can } = useSession();
  const live = !['shipped', 'closed', 'cancelled'].includes(row.state);
  const canAllocate = live && row.lines.some(line => Number(line.unallocated_qty) > 0);
  const dockReturn = row.lines.some(line => line.allocations?.some(a =>
    a.crossdock && Number(a.picked_qty) > Number(a.shipped_qty)));
  const needsReservation = row.lines.some(line => line.allocations?.some(a => a.state === 'allocated'));
  const canReserve = live && needsReservation && can('outbound.reserve');
  const canPick = live && !needsReservation && can('task.write') &&
    row.lines.some(line => Number(line.ready_to_pick_qty) > 0);
  const canShip = live && can('outbound.ship') && row.lines.some(line =>
    line.staged?.some(b => Number(b.qty) > 0 && ['bound', 'partially_shipped'].includes(b.state)));
  return (
    <>
      <StateFacts items={[
        { label: '单据状态', value: <StatusTag subject="outbound" state={row.state} /> },
        { label: '货主', value: row.owner_code ?? '未知' },
        { label: '优先级', value: row.priority === 'urgent' ? '紧急' : '普通' },
        { label: '发运要求', value: row.dispatch_mode === 'checked' ? '逐行复核装车' : '直接发运' },
        { label: '承诺发运', value: row.promised_at ? new Date(row.promised_at).toLocaleString() : '未知' },
        { label: '暂存位', value: row.staging_code ?? '未指定' },
        { label: '需求/已发运',
          value: `${describeQty(row.demand_by_uom)} / ${describeQty(row.shipped_by_uom)}` },
        { label: '创建', value: row.created_at?.replace('T', ' ').slice(0, 19) },
        { label: '关闭', value: row.closed_at?.replace('T', ' ').slice(0, 19) },
      ]} />

      <Space wrap style={{ marginBottom: 8 }}>
        <Link to={`/tasks?search=${encodeURIComponent(row.order_no)}`}>
          <Button size="small" type="link">查看相关任务</Button>
        </Link>
        <Link to={`/inventory?location_id=${row.staging_location_id ?? ''}`}>
          <Button size="small" type="link">查看暂存位库存</Button>
        </Link>
        <Link to={`/reports`}>
          <Button size="small" type="link">在报表中追溯</Button>
        </Link>
      </Space>

      <Space wrap style={{ marginBottom: 12 }}>
        <DocumentReview key={row.id + row.state} kind="outbound" id={row.id} eligible={row.state === 'open'}>
          {canAllocate && can('outbound.allocate') && (
          <OperationForm
            capabilityId="CAP-OUT-002"
            title={`分配 ${row.order_no}`}
            buttonLabel={row.state === 'open' ? '自动分配' : '补充分配'}
            buttonProps={{ type: 'primary', size: 'small' }}
            base={{ order_id: row.id }}
            description="只为未分配需求选择库存。分配后请确认预占，缺货部分可在到货后继续分配。"
            fields={[]}
            onDone={onChanged}
          />
        )}
        </DocumentReview>
        {canReserve && (
          <OperationForm
            capabilityId="CAP-OUT-003"
            title={`预占 ${row.order_no}`}
            buttonLabel="确认预占"
            buttonProps={{ type: 'primary', size: 'small' }}
            base={{ order_id: row.id }}
            fields={[]}
            description="预占把已分配库存锁定给本单；锁定失败会说明原因。"
            onDone={onChanged}
          />
        )}
        {canPick && (
          <OperationForm
            capabilityId="CAP-WEB-014"
            title={`创建拣货任务 ${row.order_no}`}
            buttonLabel={row.lines.some(line => Number(line.picked_qty) > 0) ? '继续拣货' : '创建拣货任务'}
            description="只派发已预占、尚未拣出且没有在办任务的数量。短拣后请先核实原库位实物。"
            buttonProps={{ size: 'small' }}
            base={{ order_id: row.id }}
            fields={[
              { name: 'staging_location_id', label: '暂存库位',
                rules: [{ required: true, message: '选择暂存库位' }],
                initialValue: row.staging_location_id ?? undefined,
                render: () => <ObjectPicker kind="location" warehouseId={scope.warehouseId}
                  placeholder="暂存库位" /> },
            ]}
            onDone={onChanged}
          />
        )}
        {canShip && <ShipmentPanel row={row} onChanged={onChanged} />}
        {live && dockReturn && can('outbound.cancel') && <Tag color="orange">越库实物请先退拣回原月台，再办理取消或余量处置</Tag>}
        {!dockReturn && can('outbound.cancel') && !['shipped', 'partially_shipped', 'closed', 'cancelled'].includes(row.state) &&
          !row.shipments.some(shipment => shipment.state === 'draft') && (
          <OperationForm
            capabilityId="CAP-OUT-008"
            title={`取消 ${row.order_no}`}
            buttonLabel="取消"
            buttonProps={{ size: 'small', danger: true }}
            base={{ order_id: row.id }}
            description="取消会释放已暂存与已预占库存；已发运的部分不会回退。"
            fields={[{ name: 'reason', label: '原因', rules: [{ required: true, message: '需要原因' }] }]}
            onDone={onChanged}
          />
        )}
        {row.state === 'shipped' && row.lines.every(line => Number(line.remaining_qty) === 0) && can('outbound.write') && (
          <OperationForm
            capabilityId="CAP-WEB-012"
            title={`关闭 ${row.order_no}`}
            buttonLabel="关闭单据"
            buttonProps={{ size: 'small' }}
            base={{ order_id: row.id }}
            description="关闭只改变单据状态，库存已由发运过账扣减。"
            fields={[]}
            onDone={onChanged}
          />
        )}
      </Space>

      <Disposition key={row.id + row.state} row={row} onChanged={onChanged} />
      <Table
        size="small"
        rowKey="line_no"
        scroll={{ x: 1050 }}
        pagination={false}
        dataSource={row.lines}
        columns={[
          { title: '#', dataIndex: 'line_no', width: 50 },
          { title: '物料', width: 170,
            render: (_: unknown, line: DocumentLine) => line.sku ?? line.product_id },
          { title: '最短剩余效期', width: 126, dataIndex: 'min_remaining_days',
            render: days => days ? days + ' 天' : '未约定' },
          { title: '需求', width: 100,
            render: (_: unknown, line) => <Quantity value={line.qty} uom={line.uom} /> },
          { title: '已分配', width: 100,
            render: (_: unknown, line) => <Quantity value={line.allocated_qty} uom={line.uom} /> },
          { title: '待分配', width: 100,
            render: (_: unknown, line) => <Quantity value={line.unallocated_qty} uom={line.uom} /> },
          { title: '预占未拣', width: 100,
            render: (_: unknown, line) => <Quantity value={line.unpicked_reserved_qty} uom={line.uom} /> },
          { title: '已拣', width: 100,
            render: (_: unknown, line) => <Quantity value={line.picked_qty} uom={line.uom} /> },
          { title: '已发运', width: 100,
            render: (_: unknown, line) => <Quantity value={line.shipped_qty} uom={line.uom} /> },
          { title: '已终止', width: 100,
            render: (_: unknown, line) => <Quantity value={line.waived_qty} uom={line.uom} /> },
          { title: '剩余', width: 100,
            render: (_: unknown, line) => <Quantity value={line.remaining_qty} uom={line.uom} /> },
          { title: '状态', dataIndex: 'state', width: 110,
            render: (value: string, line) => Number(line.waived_qty) > 0 ?
              <Tag>余量已终止</Tag> : <StatusTag subject="outbound" state={value} /> },
          { title: '暂存', width: 90,
            render: (_: unknown, line) => (line.staged ?? []).length },
          { title: '包装单元', dataIndex: 'packing_units', width: 90,
            render: (value: number | undefined) => value ?? 0 },
        ]}
        expandable={{
          expandedRowRender: (line) => (
            <Space direction="vertical" style={{ width: '100%' }}>
              <Table
                size="small"
                rowKey={(item) => String(item.id)}
                pagination={false}
                dataSource={line.staged ?? []}
                columns={[
                  { title: '批次', dataIndex: 'lot_code', width: 90 },
                  { title: '暂存位', dataIndex: 'staging_code', width: 110 },
                  { title: '容器', dataIndex: 'hu_code', width: 110 },
                  { title: '剩余', dataIndex: 'qty', width: 100 },
                  { title: '已发运', dataIndex: 'shipped_qty', width: 100 },
                  { title: '包装单元', dataIndex: 'packing_code', width: 110,
                    render: (value: string | null) => value ?? '—' },
                  { title: '状态', dataIndex: 'state', width: 110,
                    render: (value: string) => <StatusTag state={value} /> },
                ]}
              />
              {line.allocations && line.allocations.length > 0 && (
                <Table
                  size="small"
                  rowKey="id"
                  pagination={false}
                  dataSource={line.allocations}
                  columns={[
                    { title: '来源', width: 155, render: (_, a) => a.crossdock ? <Space wrap>
                      <Tag color="blue">收货越库</Tag>
                      {live && a.state === 'reserved' && !Number(a.picked_qty) && can('outbound.cancel') &&
                        can('stock.read') && can('inbound.read') &&
                        <OperationForm capabilityId="CAP-XD-003" buttonLabel="解除越库" title="解除越库预占"
                          base={{ order_id: row.id, warehouse_id: row.warehouse_id, owner_id: row.owner_id,
                            allocation_id: a.id }} onDone={onChanged} clearOnClose
                          description={row.order_no + ' 将释放 ' + a.qty + ' ' + line.uom + ' 并恢复待上架。请先核对实物和拣货任务。'}
                          fields={[{ name: 'reason', label: '解除依据', render: () => <Input maxLength={120} />,
                            rules: [{ required: true }] }]} />}
                    </Space> : '常规分配' },
                    { title: '库位', dataIndex: 'location_id', width: 100 },
                    { title: '身份', dataIndex: 'identity_id', width: 100 },
                    { title: 'HU', dataIndex: 'hu_id', width: 90,
                      render: (value: number | null) => value ?? '散货' },
                    { title: '分配量', dataIndex: 'qty', width: 100 },
                    { title: '已拣', dataIndex: 'picked_qty', width: 90 },
                    { title: '已发运', dataIndex: 'shipped_qty', width: 90 },
                    { title: '状态', dataIndex: 'state', width: 110,
                      render: (value: string) => <StatusTag state={value} /> },
                  ]}
                />
              )}
            </Space>
          ),
        }}
      />

      <PackingUnits order={row} onChanged={onChanged} />

      {row.shipments.length > 0 && (
        <Card size="small" title="发运记录" style={{ marginTop: 12 }}>
          <Table
            size="small"
            rowKey="id"
            pagination={false}
            dataSource={row.shipments}
            columns={[
              { title: '发运单', dataIndex: 'shipment_no', width: 180 },
              { title: '状态', dataIndex: 'state', width: 110,
                render: (value: string) => <StatusTag state={value} /> },
              { title: '承运', dataIndex: 'carrier_ref', width: 120,
                render: (value: string | null) => value ?? '—' },
              { title: '行数', width: 80,
                render: (_: unknown, shipment) => shipment.lines.length },
              { title: '现场记录', render: (_: unknown, shipment) => row.dispatch_mode === 'checked'
                ? <CheckTrace shipment={shipment} /> : '直接发运' },
              { title: '发运时间', dataIndex: 'shipped_at', width: 170,
                render: (value: string | null) => value?.replace('T', ' ').slice(0, 19) ?? '—' },
            ]}
          />
          <div style={{ marginTop: 8 }}>
            <Space wrap>
              {live && can('outbound.ship') && row.shipments.filter(shipment => shipment.state === 'draft').map(shipment => (
                <DispatchOperations key={shipment.id} row={row} shipment={shipment} onChanged={onChanged} />
              ))}
            </Space>
          </div>
        </Card>
      )}
    </>
  );
}

function ShipmentPanel({ row, onChanged }: { row: OutboundOrderRow; onChanged: () => void }) {
  const bindings = row.lines.flatMap((line) => (line.staged ?? [])
    .filter(item => ['bound', 'partially_shipped'].includes(item.state) && Number(item.qty) > 0 &&
      !item.draft_no && (!item.packing_unit_id || item.packing_state === 'sealed'))
    .map(item => ({ ...item, line_no: line.line_no, sku: line.sku, uom: line.uom })));
  if (bindings.length === 0) {
    return (
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        暂无可发运货物，请确认拣货、封箱和已有发运草稿。
      </Typography.Text>
    );
  }
  return (
    <OperationForm
      capabilityId="CAP-WEB-010"
      title={`从暂存创建发运单 ${row.order_no}`}
      buttonLabel="创建发运单"
      buttonProps={{ size: 'small' }}
      base={{ order_id: row.id }}
      description="请复核货物与数量。本次不发的行填 0，已封箱货物须整箱选择。创建后请绑定包装再发运。"
      fields={[
        { name: 'shipment_no', label: '发运单号',
          rules: [{ required: true, message: '需要发运单号' }] },
        { name: 'carrier_ref', label: '承运参考（可选）' },
        ...bindings.map((item, index) => ({
          name: `quantity_${item.id}`,
          label: `第 ${index + 1} 份 · ${item.sku} · ${item.packing_code ?? item.hu_code ?? '散件'} · 可发 ${item.qty} ${item.uom}`,
          initialValue: item.qty,
          rules: [{ required: true, message: '请确认本次发运数量' }],
        })),
      ]}
      payload={(values) => ({
        shipment_no: values.shipment_no,
        carrier_ref: values.carrier_ref || undefined,
        lines: bindings.filter(item => Number(values[`quantity_${item.id}`]) !== 0).map(binding => ({
          binding_id: binding.id,
          qty: String(values[`quantity_${binding.id}`]),
        })),
      })}
      onDone={onChanged}
    />
  );
}

function PickTasks() {
  const query = useConsoleQuery((token, filters) => loadTasks(token, { ...filters, kind: ['pick'] }),
    { pageSize: 25 });
  const rows = (query.rows as { rows?: import('../../api/console').TaskRow[] }).rows ?? [];
  return (
    <Card size="small" title="拣货任务" extra={<Button size="small"
      onClick={() => void query.reload()}>刷新</Button>}>
      {query.error && <Alert type="error" showIcon message={query.error} />}
      <Table
        size="small"
        rowKey="id"
        loading={query.loading}
        dataSource={rows}
        pagination={{ current: query.page + 1, pageSize: query.pageSize, total: query.total,
          onChange: (page) => query.setPage(page - 1) }}
        columns={[
          { title: '任务号', dataIndex: 'task_no', width: 180 },
          { title: '状态', dataIndex: 'state', width: 110,
            render: (value: string) => <StatusTag state={value} /> },
          { title: '执行人', dataIndex: 'assigned_to', width: 120,
            render: (value: string | null) => value ?? '未分派' },
          { title: '行数', dataIndex: 'line_count', width: 70 },
          { title: '已确认', dataIndex: 'confirmed_lines', width: 80 },
          { title: '已过账', dataIndex: 'posted_lines', width: 80 },
        ]}
        expandable={{
          expandedRowRender: (row) => (
            <Space direction="vertical" style={{ width: '100%' }}>
              <TaskLines row={row} />
              <TaskOperations task={row} onChanged={() => void query.reload()} />
            </Space>
          ),
        }}
      />
    </Card>
  );
}
