import { Alert, Button, Card, Space, Table, Typography } from 'antd';
import { useSession } from '../../app/session-context';
import { OperationForm } from '../../components/console/OperationForm';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { scopeKey, type Production } from './facts';

type Action = 'stop' | 'cancel' | 'close';
const labels = { stop: '停止供料', cancel: '取消未实作工单', close: '核清结单' };
const warning = {
  stop: '停供后不再允许追加预占、备料、送达和交接。已有占用保留，仍须核对线边实物、退料和消耗。',
  cancel: '仅限尚未实作的工单。取消后释放整单未用占用，原工单和审批历史保留。',
  close: '关闭后释放未用占用，终止剩余需求。请确认实际消耗、退料和完工通知均已登记。关闭不会补记或冲销库存。',
};
type Line = { sku: string; uom: string; qty: string; reserved: string; issued: string; returned: string;
  consumed: string; unissued: string };
type Review = { digest?: string; allowed: Action[]; lines: Line[]; blockers: string[];
  history: { action: Action; reason: string; actor: string; at: string; lines: Line[] }[] };

function Totals({ lines }: { lines: Line[] }) {
  return <Table size="small" rowKey="sku" dataSource={lines} pagination={{ pageSize: 6, hideOnSinglePage: true }}
    columns={[{ title: '物料', dataIndex: 'sku' }, { title: '单位', dataIndex: 'uom' },
      { title: '需求', dataIndex: 'qty' }, { title: '处置前占用', dataIndex: 'reserved' },
      { title: '已出账', dataIndex: 'issued' }, { title: '实际消耗', dataIndex: 'consumed' },
      { title: '制造实退', dataIndex: 'returned' }, { title: '未出账', dataIndex: 'unissued' }]} />;
}

export function Settlement({ order, done }: { order: Production; done: () => void }) {
  const { can } = useSession();
  const { data, loading, error, reload } = useCapabilityRead<Review>('CAP-PROD-009', scopeKey(order));
  if (error) return <Alert type="error" message={error} />;
  if (!data || loading) return <Typography.Text>正在核对工单余量…</Typography.Text>;
  if (!data.history.length && order.state !== 'released') return null;
  return <Card size="small" title="供料余量与结单" extra={<Button size="small" onClick={reload}>核对余量</Button>}>
    <Space direction="vertical" style={{ width: '100%' }}>
      {data.lines.length > 0 && <Totals lines={data.lines} />}
      {data.blockers.length > 0 && <Alert showIcon type="warning" message={data.blockers.join(' ')} />}
      {data.digest && can('production.close') && <Space wrap>
        {data.allowed.map(action => <OperationForm key={action + data.digest} capabilityId="CAP-PROD-010"
          title={labels[action]} buttonLabel={labels[action]} description={warning[action]}
          buttonProps={{ size: 'small', danger: true }} base={{ ...scopeKey(order), action, digest: data.digest }}
          fields={[{ name: 'reason', label: '处置依据', rules: [{ required: true, message: '请核实并填写依据' }] }]}
          onDone={done} />)}
      </Space>}
      {data.history.map(h => <div key={h.action}>
        <Typography.Text strong>{labels[h.action]} · {h.actor} · {new Date(h.at).toLocaleString()}</Typography.Text>
        <Typography.Paragraph>{h.reason}</Typography.Paragraph>
        <Totals lines={h.lines} />
      </div>)}
    </Space>
  </Card>;
}
