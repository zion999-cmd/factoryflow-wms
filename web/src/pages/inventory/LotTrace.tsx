import { Alert, Button, Card, Drawer, Input, Space, Table, Tabs, Typography } from 'antd';
import { useState } from 'react';
import { invokeRead } from '../../api/commands';
import { useSession } from '../../app/session-context';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { useConsoleQuery } from '../../components/console/useConsoleQuery';
import { OrderDetail } from '../inbound/InboundPage';
import { qualityName } from '../inbound/putawayFacts';
import { ProductionDetail } from '../production/ProductionPage';
import { OriginalOrder } from '../outbound/OutboundPage';
import { movementName, traceViews } from './lotFacts';

type Lot = { id: number; sku: string; lot_code: string; supplier_lot: string | null;
  expiry_date: string | null; batch_blocked: boolean };
const usage = new Map(Object.entries({
  deliver: '送达', handover: '交接', consume: '消耗', return: '退回',
}));
type Fact = { event_no?: string; action?: string; issued_qty?: string; id: number; qty: string; uom: string; location?: string; order_id?: number; order_no?: string;
  at?: string; hu_code?: string; serial_no?: string; quality_status?: string; receipt_no?: string;
  shipment_no?: string; customer_ref?: string; supplier_ref?: string; movement_type?: string;
  reserved?: string; held?: string };
type Result<T> = { rows: T[]; result: { total: number; sku?: string; lot_code?: string } };

function useTrace<T>(owner: number, view: string, lot?: number) {
  return useConsoleQuery(async (token, filters) => {
    const answer = (await invokeRead<Result<T>>(token, 'CAP-INV-001', {
      action: 'lot_trace', view, owner_id: owner, ...filters, ...(lot ? { lot_id: lot } : {}),
    })).result;
    return { ...answer.result, rows: answer.rows };
  }, { pageSize: 12 });
}

export function LotTrace() {
  const { scopeGeneration } = useSession();
  return <ScopedTrace key={scopeGeneration} />;
}

function ScopedTrace() {
  const { scope } = useSession();
  const [owner, setOwner] = useState(scope.ownerId);
  if (!scope.warehouseId) return <Alert type="info" message="请先选择追溯仓库。" />;
  return <Card size="small" title="问题批次定位"
    extra={<ObjectPicker kind="owner" placeholder="选择追溯货主" style={{ width: 240 }}
      value={owner} disabled={!!scope.ownerId} onChange={setOwner} />}>
    {owner ? <LotList key={owner} owner={owner} />
      : <Typography.Text type="secondary">选择货主后可查曾在本仓过账的批次，包括已发完的批次。</Typography.Text>}
  </Card>;
}

function LotList({ owner }: { owner: number }) {
  const query = useTrace<Lot>(owner, 'lots');
  const [id, setId] = useState<number>();
  const [product, setProduct] = useState<number | null>(null);
  const [search, setSearch] = useState('');
  return <>
    <Space wrap style={{ marginBottom: 12 }}>
      <ObjectPicker kind="product" ownerId={owner} value={product} onChange={setProduct}
        style={{ width: 230 }} placeholder="按物料筛选" />
      <Input.Search allowClear placeholder="物料编码、批号或供应商批号" style={{ width: 330 }}
        value={search} onChange={event => setSearch(event.target.value)}
        onSearch={term => query.apply({ ...(product ? { product_id: product } : {}), search: term.trim() })}
        enterButton="查询批次" />
      <Typography.Text type="secondary">含历史清零批次。查询不改变锁批状态。</Typography.Text>
    </Space>
    {query.error && <Alert type="error" message={query.error} />}
    <Table<Lot> rowKey="id" loading={query.loading} dataSource={query.rows.rows ?? []} size="small"
      pagination={{ current: query.page + 1, pageSize: query.pageSize, total: query.total,
        showSizeChanger: false, showTotal: n => `共 ${n} 个批次`, onChange: p => query.setPage(p - 1) }}
      columns={[
        { title: '物料', dataIndex: 'sku' },
        { title: '批号', dataIndex: 'lot_code' },
        { title: '供应商批号', render: (_, row) => row.supplier_lot || '未知' },
        { title: '有效期截止日', render: (_, row) => row.expiry_date ?? '未知' },
        { title: '批次限制', render: (_, row) => row.batch_blocked ? '已锁批' : '未锁批' },
        { title: '操作', render: (_, row) => <Button type="link" size="small"
          onClick={() => setId(row.id)}>追溯流向</Button> },
      ]} />
    {id && <Flows owner={owner} id={id} close={() => setId(undefined)} />}
  </>;
}

function Flows({ id, owner, close }: { id: number; owner: number; close: () => void }) {
  const { can } = useSession();
  const [view, setView] = useState('positions');
  return <Drawer open onClose={close} title="批次影响范围" width="min(1100px, 94vw)">
    <Alert type="info" showIcon message="已发数量保留历史发运事实。退回、在库与占用可能重叠，请分开核实。"
      description="生产占用、送达、交接、消耗需分开核对，勿相加。客户参考用于核对订单，实际召回需另行处理。" />
    <Tabs activeKey={view} onChange={setView} items={traceViews(can('inbound.read'), can('outbound.read'), can('production.read'))} />
    <FlowRows key={view} owner={owner} id={id} view={view} />
  </Drawer>;
}

function FlowRows({ id, owner, view }: { id: number; owner: number; view: string }) {
  const [order, setOrder] = useState<number>();
  const query = useTrace<Fact>(owner, view, id);
  const inbound = view === 'receipts';
  const { can } = useSession();
  const production = view === 'production' || view === 'usage';
  const docs = production || inbound || view === 'reserved' || view === 'shipped';
  const refresh = () => void query.reload();
  if (query.error) return <Alert type="error" message={query.error} />;
  return <>
    <Space style={{ marginBottom: 10 }}>
      {query.rows.sku && <Typography.Text strong>{query.rows.sku} · {query.rows.lot_code}</Typography.Text>}
      <Button size="small" onClick={refresh}>刷新当前视图</Button>
    </Space>
    <Table<Fact> dataSource={query.rows.rows ?? []} loading={query.loading} size="small" rowKey="id"
      scroll={{ x: 900 }} pagination={{ current: query.page + 1, pageSize: query.pageSize, total: query.total,
        showSizeChanger: false, showTotal: n => `共 ${n} 条`, onChange: p => query.setPage(p - 1) }}
      columns={[
        { title: '时间', hidden: view === 'positions', render: (_, row) => row.at?.slice(0, 19).replace('T', ' ') ?? '未知' },
        { title: '原单', hidden: !docs, render: (_, row) => <Button type="link" size="small"
          onClick={() => setOrder(row.order_id)}>{row.order_no}</Button> },
        { title: inbound ? '收货单' : '发运单', hidden: !inbound && view !== 'shipped',
          render: (_, row) => row.receipt_no ?? row.shipment_no },
        { title: inbound ? '供应商参考' : '客户参考', hidden: production || !docs,
          render: (_, row) => row.supplier_ref || row.customer_ref || '未知' },
        { title: '作业', hidden: view !== 'movements', render: (_, row) => movementName(row.movement_type) },
        { title: '现场凭据', hidden: view !== 'usage', dataIndex: 'event_no' },
        { title: '生产作业', hidden: view !== 'usage', render: (_, row) => usage.get(row.action ?? '') },
        { title: '本次出账', hidden: view !== 'usage', dataIndex: 'issued_qty' },
        { title: view === 'usage' ? '供料点' : '库位', hidden: view === 'shipped', dataIndex: 'location' },
        { title: '质量', hidden: docs, render: (_, row) => qualityName(row.quality_status) },
        { title: '容器 / 序列号', render: (_, row) => [row.hu_code, row.serial_no].filter(Boolean).join(' / ') || '—' },
        { title: '数量', render: (_, row) => `${row.qty} ${row.uom}` },
        { title: '预占', hidden: view !== 'positions', dataIndex: 'reserved' },
        { title: '冻结', hidden: view !== 'positions', dataIndex: 'held' },
      ]} />
    {inbound && <Typography.Text type="secondary">
      仅列能由过账记录核对的收货行。超收差异转入等其他入账请查库存流转。
    </Typography.Text>}
    {order && production && <Drawer open title="追溯生产工单" width={980} onClose={() => setOrder(undefined)}>
      <ProductionDetail id={order} analyse={can('inbound.read') && can('outbound.read')} reload={refresh} />
    </Drawer>}
    {order && !production && (inbound
      ? <Drawer open title="追溯入库原单" width={860} onClose={() => setOrder(undefined)}>
        <OrderDetail id={order} onChanged={refresh} /></Drawer>
      : <OriginalOrder id={order} close={() => setOrder(undefined)} refresh={refresh} />)}
  </>;
}
