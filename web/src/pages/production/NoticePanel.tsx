import { Alert, Button, Card, Drawer, Form, Input, Select, Table, Typography } from 'antd';
import { useState } from 'react';
import { invokeRead } from '../../api/commands';
import { useSession } from '../../app/session-context';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { OperationForm } from '../../components/console/OperationForm';
import { useConsoleQuery } from '../../components/console/useConsoleQuery';
import { OrderDetail } from '../inbound/InboundPage';
import { scopeKey, type Production } from './facts';

type Notice = { reference: string; inbound_id: number; inbound_no: string; sku: string; kind: string;
  qty: string; received: string; putaway: string; uom: string; actor: string; state: string; at: string };
const kinds = new Map([['finished', '完工入库'], ['unused', '制造退料'], ['defect', '不良退料']]);
const states = new Map([['draft', '待下达'], ['open', '待收货'], ['partially_received', '部分收货'],
  ['received', '已收货'], ['closed', '已关闭'], ['cancelled', '已取消']]);
const required = [{ required: true, message: '请填写此项' }];
const write = 'CAP-PROD-007';
const reference = { name: 'reference', label: '原始通知号', rules: required };

function useMayCreate() {
  const { can } = useSession();
  return ['production.write', 'inbound.write', 'task.read', 'inbound.read', 'stock.read'].every(p => can(p));
}

export function ReturnNotice({ order, task, qty, done }: {
  order: Production; task: number; qty: string; done: () => void;
}) {
  const allowed = useMayCreate();
  if (!allowed) return null;
  return <OperationForm clearOnClose capabilityId={write} title="制造退料通知" buttonLabel="制造退料通知"
    buttonProps={{ size: 'small' }} base={{ ...scopeKey(order), task_id: task }} onDone={done}
    description="按本次交接的剩余实物登记，通知量将不再允许登记消耗。请从入库单核实实际退回数量，不良品必须隔离。"
    fields={[reference, { name: 'kind', label: '退回类型', rules: required,
      render: () => <Select options={[{ value: 'unused', label: '未用余料（待检）' }, { value: 'defect', label: '不良退回' }]} /> },
    { name: 'qty', label: '退回数量', initialValue: qty, rules: required }]} />;
}

function Output({ owner, value, onChange }: { owner: number; value?: number; onChange?: (v: number | null) => void }) {
  const form = Form.useFormInstance();
  return <ObjectPicker kind="product" ownerId={owner} value={value} placeholder="检索成品"
    onChange={(id, item) => { onChange?.(id); form.setFieldValue('uom', item?.uom); }} />;
}

export function NoticePanel({ order, done }: { order: Production; done: () => void }) {
  const [detail, setDetail] = useState<number>();
  const create = useMayCreate();
  const query = useConsoleQuery(async (token, { limit, offset }) =>
    (await invokeRead<{ rows: Notice[]; total: number }>(token, 'CAP-PROD-008',
      { ...scopeKey(order), limit, offset })).result, { pageSize: 6 });
  return <Card title="完工与退料入库" size="small" extra={create && order.state === 'released' &&
    <OperationForm clearOnClose capabilityId={write} title="登记完工通知" buttonLabel="登记完工通知" onDone={done}
      description="按生产报告登记本次交付的一种成品。仅生成入库草稿，需另行审核、下达和接收。"
      fields={[reference,
        { name: 'product', label: '产出物料', render: () => <Output owner={order.owner_id} />, rules: required },
        { name: 'uom', label: '基本单位', render: () => <Input readOnly />, rules: required },
        { name: 'qty', label: '本次产量', rules: required }]}
      payload={v => ({ ...scopeKey(order), kind: 'finished', reference: v.reference,
        item: { product_id: v.product, qty: v.qty, uom: v.uom } })} />}>
    {query.error && <Alert type="error" message={query.error} />}
    <Typography.Text type="secondary">按入库单核对通知与实收。已上架数量按已完成的上架需求统计。</Typography.Text>
    <Table<Notice> size="small" rowKey="inbound_id" loading={query.loading} dataSource={query.rows.rows ?? []}
      pagination={{ total: query.total, current: query.page + 1, pageSize: query.pageSize, hideOnSinglePage: true,
        showSizeChanger: false, onChange: n => query.setPage(n - 1) }}
      columns={[
        { title: '原始通知', dataIndex: 'reference' }, { title: '类别', render: (_, r) => kinds.get(r.kind) },
        { title: '入库单', render: (_, r) => <Button size="small" type="link" onClick={() => setDetail(r.inbound_id)}>
          {r.inbound_no}</Button> }, { title: '状态', render: (_, r) => states.get(r.state) ?? '待核实' },
        { title: '物料', render: (_, r) => r.sku + ' · ' + r.uom },
        { title: '通知', dataIndex: 'qty' }, { title: '实收', dataIndex: 'received' },
        { title: '已上架', dataIndex: 'putaway' }, { title: '登记人', dataIndex: 'actor' },
      ]} />
    {detail && <Drawer title="生产关联入库单" open width={910} onClose={() => setDetail(undefined)}>
      <OrderDetail id={detail} onChanged={() => void query.reload()} /></Drawer>}
  </Card>;
}
