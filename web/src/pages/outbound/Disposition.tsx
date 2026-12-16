import { Alert, Button, Collapse, Space, Table, Typography } from 'antd';
import { Putback, ReturnedItems } from './Putback';
import { useState } from 'react';
import type { OutboundOrderRow, RemainderLine } from '../../api/console';
import { useSession } from '../../app/session-context';
import { Quantity } from '../../components/Quantity';
import { OperationForm } from '../../components/console/OperationForm';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';

const actionNames = { putback: '退拣回原位', stop: '终止未发余量', discard_plan: '放弃未预占计划', reopen: '恢复误完结单据' };
type Action = keyof typeof actionNames;
const hints = {
  stop: '关闭原单，终止所有未发需求并释放相应未拣预占。原始需求和已发货物保持不变。',
  discard_plan: '放弃所有未预占计划。已预占及已发数量保留，之后可补充分配。',
  reopen: '请先核实原发运记录和剩余需求。仅恢复履约，不会重发或扣减库存。',
};

function Impact({ lines }: { lines: RemainderLine[] }) {
  return <Table size="small" rowKey="line_no" pagination={false} dataSource={lines} columns={[
    { title: '行', dataIndex: 'line_no' }, { title: '物料', dataIndex: 'sku' },
    ...([['需求', 'qty'], ['已发', 'shipped'], ['未发', 'remaining'], ['未预占计划', 'unreserved'],
      ['剩余预占', 'held']] as const).map(([title, key]) => ({
      title, render: (_: unknown, row: RemainderLine) => <Quantity value={row[key]} uom={row.uom} />,
    })),
  ]} scroll={{ x: 'max-content' }} />;
}

function Preview({ action, row, done }: { action: Exclude<Action, 'putback'>; row: OutboundOrderRow; done: () => void }) {
  const { data, loading, error, reload } = useCapabilityRead<{
    lines: RemainderLine[]; digest: string; order_no: string;
  }>('CAP-OUT-017', { order_id: row.id, action });
  return <Space direction="vertical" style={{ width: '100%' }}>
    <Alert type={error ? 'error' : 'warning'} showIcon message={error || hints[action]}
      action={<Button size="small" onClick={reload} loading={loading}>重新核对</Button>} />
    {data && !loading && <><Impact lines={data.lines} />
      <OperationForm key={data.digest} capabilityId="CAP-OUT-018" buttonLabel="确认处置"
        title={actionNames[action] + ' ' + data.order_no} description={hints[action]}
        buttonProps={{ danger: true, size: 'small' }}
        base={{ order_id: row.id, action, digest: data.digest }}
        fields={[{ name: 'reason', label: '处置依据', rules: [{ required: true, message: '请记录核实依据' }] }]}
        onDone={done} /></>}
  </Space>;
}

export function Disposition({ row, onChanged }: { row: OutboundOrderRow; onChanged: () => void }) {
  const { can } = useSession();
  const [action, setAction] = useState<Action>();
  const actions: Action[] = [];
  const live = !['shipped', 'closed', 'cancelled'].includes(row.state);
  const hasRemainder = row.lines.some(line => Number(line.remaining_qty) > 0);
  const hasStaged = row.lines.some(line => line.staged?.some(b =>
    ['bound', 'partially_shipped'].includes(b.state) && Number(b.qty) > 0));
  if (can('outbound.read') && can('outbound.cancel') && !hasStaged &&
      !row.shipments.some(shipment => shipment.state === 'draft')) {
    if (live && row.lines.some(line => line.allocations?.some(a => a.state === 'allocated'))) actions.push('discard_plan');
    if (row.state === 'partially_shipped' && hasRemainder) actions.push('stop');
    if (['closed', 'shipped'].includes(row.state) && hasRemainder &&
        row.lines.some(line => Number(line.shipped_qty) > 0)) actions.push('reopen');
  }
  if (live && hasStaged && ['outbound.read', 'outbound.cancel', 'task.execute', 'task.post'].every(p => can(p))
      && !row.shipments.some(shipment => shipment.state === 'draft')) actions.push('putback');
  if (!actions.length && !row.dispositions?.length) return null;
  return <Space direction="vertical" style={{ width: '100%', marginBottom: 12 }}>
    {actions.length > 0 && <Space wrap>{actions.map(key =>
      <Button key={key} size="small" onClick={() => setAction(action === key ? undefined : key)}>
        {action === key ? '收起核对' : actionNames[key]}
      </Button>)}</Space>}
    {action === 'putback' && actions.includes(action) &&
      <Putback orderId={row.id} done={() => { setAction(undefined); onChanged(); }} />}
    {action && action !== 'putback' && actions.includes(action) && <Preview key={action} action={action} row={row}
      done={() => { setAction(undefined); onChanged(); }} />}
    {!!row.dispositions?.length && <Collapse size="small" items={row.dispositions.map((entry, index) => ({
      key: index, label: actionNames[entry.action] + ' · ' + entry.actor + ' · ' + new Date(entry.at).toLocaleString(),
      children: <><Typography.Paragraph>{entry.reason}</Typography.Paragraph>
        {entry.previous_close && <div>原关闭时间 {new Date(entry.previous_close).toLocaleString()}</div>}
        {entry.action === 'putback' ? <ReturnedItems items={entry.returns} /> : <Impact lines={entry.lines} />}</>,
    }))} />}
  </Space>;
}
