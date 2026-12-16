import { Alert, Button, Card, Input, Space, Table, Typography } from 'antd';
import { useState } from 'react';
import { useSubmission } from '../../api/submission';
import { ApprovalAction } from '../../components/console/ApprovalAction';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { Quantity } from '../../components/Quantity';

interface Item {
  line_no: number; sku: string; lot_code: string | null; uom: string; expected: string;
  arrived: string; accepted: string; received: string; missing: string;
}
export interface Evidence {
  receipt_no: string; order_no: string; items: Item[]; reason?: string;
}
interface Preview extends Evidence {
  receipt_id: number; digest: string; pending: { approval_id: string; reason: string } | null;
}

export function ShortEvidence({ facts }: { facts: Evidence }) {
  return (
    <Space direction="vertical" style={{ width: '100%' }}>
      <Typography.Text strong>入库单 {facts.order_no} · 收货单 {facts.receipt_no}</Typography.Text>
      {facts.reason && <Typography.Text>短收原因 {facts.reason}</Typography.Text>}
      <Table<Item> rowKey="line_no" size="small" pagination={false} dataSource={facts.items}
        columns={[
          { title: '行', dataIndex: 'line_no' },
          { title: '物料 / 批次', render: (_, line) => [line.sku, line.lot_code].filter(Boolean).join(' / ') },
          { title: '需求', render: (_, line) => <Quantity value={line.expected} uom={line.uom} /> },
          { title: '本车到货', render: (_, line) => <Quantity value={line.arrived} uom={line.uom} /> },
          { title: '本车验收', render: (_, line) => <Quantity value={line.accepted} uom={line.uom} /> },
          { title: '累计验收', render: (_, line) => <Quantity value={line.received} uom={line.uom} /> },
          { title: '将短收', render: (_, line) => <Quantity value={line.missing} uom={line.uom} /> },
        ]} />
    </Space>
  );
}

function ShortForm({ data, changed }: { data: Preview; changed: () => void }) {
  const [reason, setReason] = useState(data.pending?.reason ?? '');
  const [confirmed, setConfirmed] = useState(Boolean(data.pending));
  const [warning, setWarning] = useState('');
  const { write, busy } = useSubmission();
  return (
    <Card title="核对短收影响" size="small">
      <Space direction="vertical" style={{ width: '100%' }}>
        <ShortEvidence facts={data} />
        <Alert type="warning" showIcon message="本次将结束原单全部剩余需求，库存不变。仍有后续到货时请只结束本批。" />
        <Input.TextArea aria-label="短收原因" maxLength={200} value={reason} disabled={confirmed}
          placeholder="填写供应方确认不再交付的依据" onChange={event => setReason(event.target.value)} />
        {!confirmed ? <Button disabled={reason.trim().length < 3} onClick={() => setConfirmed(true)}>
          确认剩余不再到货</Button> :
          <ApprovalAction capabilityId="CAP-IN-012" resumeId={data.pending?.approval_id}
            payload={{ receipt_id: data.receipt_id, digest: data.digest, reason }}
            label="申请短收审批" executeLabel="执行短收并关闭" onExecute={async (approvalToken, payload) => {
              if (busy || warning) return;
              const outcome = await write('CAP-IN-012', payload, { approvalToken });
              if (outcome.kind === 'done') changed();
              else if (outcome.kind === 'refused') setWarning(outcome.record.message ?? '收货事实已变化，请重新核对。');
              else setWarning('提交结果尚未确认，请先查询待确认提交。');
            }} />}
        {warning && <Alert type="warning" showIcon message={warning} />}
      </Space>
    </Card>
  );
}

export function ShortClose({ receiptId, changed }: { receiptId: number; changed: () => void }) {
  const { data, loading, error, reload } = useCapabilityRead<Preview>('CAP-IN-013', { receipt_id: receiptId });
  if (loading) return <Typography.Text>正在核对所有到货批次…</Typography.Text>;
  if (!data || error) return <Alert type="warning" message={error ?? '请重新核对收货状态。'}
    action={<Button size="small" onClick={() => void reload()}>重新核对</Button>} />;
  return <ShortForm key={data.digest} data={data} changed={changed} />;
}
