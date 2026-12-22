import { Alert, Button, Input, InputNumber, Modal, Select, Space, Table, Tag } from 'antd';
import { useState } from 'react';
import { invokeRead } from '../../api/commands';
import { useSubmission } from '../../api/submission';
import { useSession } from '../../app/session-context';
import { useConsoleQuery } from '../../components/console/useConsoleQuery';
import { ApprovalAction } from '../../components/console/ApprovalAction';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { OperationForm } from '../../components/console/OperationForm';

type Line = {
  sku: string; identity_id: number; product_id: number; location: string; location_id: number;
  lot?: string; serial?: string; hu?: string; qty: string; uom: string; received?: string;
  source_id: number; number: string; shipment_line_id: number; remaining: string; used: string;
  line_no: number; reserved: string; picked: string; shipped: string; partner?: string;
};
type Event = { id: number; line_no: number; action: string; receipt?: string; actor: string;
  pending?: boolean; scrap?: Record<string, unknown>; qty?: string; at: string; evidence: string; posting?: string; conversion?: string };
type Detail = { rows: Line[]; total: number; events: Event[]; version: number;
  source: string; state: string; approver?: string; mode?: string };
const label: Record<string, string> = { receive: '隔离实收', pass: '检验合格', fail: '检验不合格',
  release: '恢复可用', block: '转不合格', close: '确认关闭', reject: '拒收', cancel: '取消余量',
  rework: '确认返工交接', scrap: '批准报废已过账', reserve: '预占', pick: '原位拣货', unpick: '退拣', ship: '确认实际发运' };
const fact = (row: Line) => [row.sku, row.lot && '批次 ' + row.lot, row.serial && '序列 ' + row.serial,
  row.hu && '原容器 ' + row.hu, row.location].filter(Boolean).join(' · ');
const required = [{ required: true }];
const quantity = { name: 'qty', label: '实际数量', rules: required,
  render: () => <InputNumber stringMode min="0.0001" precision={4} /> };
const reason = { name: 'evidence', label: '处理依据或交接凭证', rules: required };
const read = async (token: string | null, payload: Record<string, unknown>) =>
  (await invokeRead<Detail>(token, 'CAP-RET-007', payload)).result;

export function NewReturn({ supplier = false, onDone }: { supplier?: boolean; onDone: () => void }) {
  const { scope, owners, scopeGeneration } = useSession();
  const [open, setOpen] = useState(false);
  const [owner, setOwner] = useState<number>();
  const selected = owner ?? scope.ownerId ?? (owners.length === 1 ? owners[0]?.id : undefined);
  return <>
    <Button type="primary" size="small" onClick={() => setOpen(true)}>
      {supplier ? '新建退货' : '新建退货单'}</Button>
    <Modal title={supplier ? '按实收来源申请退供' : '按原发运行申请退货'} open={open} width={910}
      destroyOnClose footer={null} onCancel={() => setOpen(false)}>
      <Select aria-label="退货货主" placeholder="选择货主" style={{ width: 300 }} value={selected}
        onChange={setOwner} options={owners.map(o => ({ value: o.id, label: o.code + ' · ' + o.name }))}/>
      {scope.warehouseId && selected ? <Sources key={scopeGeneration + '-' + selected}
        warehouse={scope.warehouseId} owner={selected} supplier={supplier}
        done={() => { setOpen(false); onDone(); }} /> :
        <Alert type="info" message="请先选定仓库和货主。" />}
    </Modal>
  </>;
}

function Sources({ supplier, warehouse, owner, done }: {
  supplier: boolean; warehouse: number; owner: number; done: () => void;
}) {
  const { write } = useSubmission();
  const [application, setApplication] = useState<Record<string, unknown> | null>(null);
  const [selected, setSelected] = useState<Line>();
  const [doc, setDoc] = useState('');
  const [why, setWhy] = useState('');
  const [qty, setQty] = useState<string | null>(null);
  const query = useConsoleQuery((token, filters) => read(token, { ...filters, owner_id: owner,
    warehouse_id: warehouse, kind: supplier ? 'receipt' : 'shipment' }), { pageSize: 6 });
  return <Space direction="vertical" style={{ width: '100%', marginTop: 10 }}>
    <Input.Search placeholder={supplier ? '按原收货单查询' : '按原发运单查询'} allowClear
      onSearch={search => query.apply({ search })}/>
    {query.error && <Alert type="error" message={query.error} />}
    <Table<Line> size="small" loading={query.loading} dataSource={query.rows?.rows ?? []}
      rowKey={r => [r.source_id, r.identity_id, r.location_id, r.line_no].join('-')}
      pagination={{ current: query.page + 1, total: query.total, pageSize: 6,
        showSizeChanger: false, onChange: p => query.setPage(p - 1) }}
      columns={[
        { title: '来源', render: (_, r) => [r.number, r.partner].filter(Boolean).join(' · ') },
        { title: '实物', render: (_, r) => fact(r) },
        { title: '原数量 / 已申请或实退 / 剩余', render: (_, r) =>
          [r.qty, r.used, r.remaining].join(' / ') + ' ' + r.uom },
        { title: '操作', render: (_, r) => Number(r.remaining) > 0 && (supplier ?
          <Button size="small" onClick={() => { setSelected(r); setApplication(null); setQty(null); }}>选用</Button> :
          <OperationForm capabilityId="CAP-RET-001" title="申请客户退货" buttonLabel="申请退货"
            description={r.number + ' · ' + fact(r)} fields={[
              { name: 'order_no', label: '退货单号', rules: required },
              { name: 'customer_ref', label: '客户参考' }, { name: 'note', label: '退货原因', rules: required },
              { ...quantity, label: '申请数量' }]}
            payload={v => ({ order_no: v.order_no, customer_ref: v.customer_ref || undefined,
              note: v.note, warehouse_id: warehouse, owner_id: owner, shipment_id: r.source_id,
              lines: [{ product_id: r.product_id, shipment_line_id: r.shipment_line_id,
                qty: String(v.qty), uom: r.uom }] })} onDone={done} />) },
      ]} />
    {selected && <>
      <strong>{selected.number} · {fact(selected)}</strong>
      <Space wrap>
        <Input placeholder="退供单号" value={doc} disabled={!!application} onChange={e => setDoc(e.target.value)}/>
        <Input placeholder="原因（至少三字）" value={why} disabled={!!application} onChange={e => setWhy(e.target.value)}/>
        <InputNumber placeholder="退供数量" stringMode value={qty} disabled={!!application}
          min="0.0001" max={selected.remaining} precision={4} onChange={setQty}/>
        <Button disabled={!doc.trim() || why.trim().length < 3 || !qty}
          onClick={() => setApplication(application ? null : {
            doc_no: doc, reason: why, warehouse_id: warehouse, receipt_id: selected.source_id,
            staged: true, post: true, lines: [{ identity_id: selected.identity_id,
              location_id: selected.location_id, qty }] })}>
          {application ? '修改申请' : '生成申请内容'}</Button>
      </Space>
      <ApprovalAction capabilityId="CAP-RET-002" payload={application} label="申请退货审批"
        description="批准绑定本行实物及数量，实际交接时才扣账。" executeLabel="批准后建立退供单"
        onExecute={async (approvalToken, approved) => {
          const result = await write('CAP-RET-002', approved, { approvalToken });
          if (result.kind === 'done') done();
        }}/>
    </>}
  </Space>;
}

export function Execution({ id, supplier = false, changed }: {
  id: number; supplier?: boolean; changed: () => void;
}) {
  const { can } = useSession();
  const { write } = useSubmission();
  const key = supplier ? { document_id: id } : { order_id: id };
  const query = useConsoleQuery(token => read(token, key));
  const data = query.rows;
  const done = () => { void query.reload(); changed(); };
  if (query.error) return <Alert type="error" message={query.error}/>;
  if (!data?.events) return null;
  const events = data.events;
  const live = !['cancelled','closed'].includes(data.state) && !events.some(e => e.action === 'close');
  const act = (action: string, other = {}, withQty = false) => {
    const quality = ['pass','fail','release','block','rework'].includes(action);
    if (!live || !can(supplier ? 'return.supplier' : quality ? 'return.quality' : 'return.write')) return null;
    return <OperationForm capabilityId={supplier ? 'CAP-RET-009' : quality ? 'CAP-RET-010' : 'CAP-RET-008'}
      base={{ ...key, action, version: data.version, ...other }} title={label[action] ?? action}
      buttonLabel={label[action] ?? action} fields={withQty ? [quantity, reason] : [reason]}
      payload={v => withQty ? { ...v, qty: String(v.qty) } : v} onDone={done} />;
  };
  return <Space direction="vertical" style={{ width: '100%' }}>
    <Space wrap><Tag>来源 {data.source || '缺少原始发运'}</Tag>
      {data.approver && <Tag>审批人 {data.approver}</Tag>}
      {events.some(e => e.action === 'close') && <Tag color="green">已关闭</Tag>}</Space>
    <Table<Line> size="small" pagination={false} dataSource={data.rows} rowKey="line_no"
      columns={[
        { title: '原单实物', render: (_, r) => fact(r) || '来源待核实' },
        { title: '申请', render: (_, r) => r.qty + ' ' + r.uom },
        { title: supplier ? '预占 / 净拣出 / 实发' : '实收', render: (_, r) =>
          supplier ? [r.reserved, r.picked, r.shipped].join(' / ') : r.received },
        { title: '可执行操作', render: (_, r) => {
          if (!live) return null;
          if (!supplier) return can('return.receive') && r.sku && Number(r.received) < Number(r.qty) &&
            <OperationForm capabilityId="CAP-RET-003" title="退货隔离收货" buttonLabel="退货收货"
              description={fact(r)} fields={[
                { name: 'receipt_no', label: '收货单号', rules: required },
                { name: 'location_id', label: '收货库位', rules: required, render: () => <ObjectPicker kind="location"/> },
                quantity, ...(r.lot ? [{ name: 'lot_code', label: '核对实物批次', rules: required }] : []),
                ...(r.serial ? [{ name: 'serial_no', label: '核对实物序列号', rules: required }] : [])]}
              payload={v => ({ return_order_id: id, receipt_no: v.receipt_no, location_id: v.location_id,
                lines: [{ line_no: r.line_no, qty: String(v.qty), lot_code: v.lot_code, serial_no: v.serial_no }] })}
              onDone={done}/>;
          if (data.mode !== 'dispatch' || data.state !== 'approved') return null;
          const line = { line_no: r.line_no };
          return <Space wrap>{Number(r.reserved) === 0 ? act('reserve', { ...line, qty: r.qty }) : <>
            {Number(r.picked) < Number(r.qty) && act('pick', line, true)}
            {Number(r.picked) > Number(r.shipped) && <>{act('unpick', line, true)}{act('ship', line, true)}</>}
          </>}</Space>;
        } },
      ]}/>
    <Table<Event> size="small" rowKey="id" dataSource={events} pagination={{ pageSize: 8 }}
      columns={[
        { title: '时间 / 经办人', render: (_, e) => e.at.slice(0,16).replace('T',' ') + ' · ' + e.actor },
        { title: '实绩', render: (_, e) => [label[e.action], e.qty].join(' ') },
        { title: '依据与流水', render: (_, e) => [e.evidence, e.posting, e.conversion].filter(Boolean).join(' · ') },
        { title: '检验处置', render: (_, e) => {
          if (live && e.pending) return <Space direction="vertical">
            {act('rework', { block_id: e.id })}
            {can('return.scrap') && e.scrap && <ApprovalAction capabilityId="CAP-RET-004"
              payload={e.scrap} label="申请报废审批" executeLabel="确认实际报废"
              description="原位核对本次不合格数量，批准后按该数量报废过账。"
              onExecute={async (approvalToken, approved) => {
                const outcome = await write('CAP-RET-004', approved, { approvalToken });
                if (outcome.kind === 'done') done();
              }}/>}
          </Space>;
          if (e.action !== 'receive') return null;
          const last = events.filter(x => x.receipt === e.receipt && x.line_no === e.line_no).at(-1)?.action;
          const item = { intake_id: e.id };
          if (last === 'receive') return <Space>{act('pass', item)}{act('fail', item)}</Space>;
          if (last === 'pass') return act('release', item);
          if (last === 'fail') return act('block', item);
          return null;
        } },
      ]}/>
    <Space wrap>
      {(!supplier || data.state === 'posted') && act('close')}
      {(!supplier || data.state === 'approved') && act('cancel')}
      {!supplier && data.state === 'open' && act('reject')}
    </Space>
  </Space>;
}
