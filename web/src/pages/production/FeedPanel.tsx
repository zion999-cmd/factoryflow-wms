import { Alert, Card, Space, Table, Tag, Typography } from 'antd';
import { useSession } from '../../app/session-context';
import { OperationForm } from '../../components/console/OperationForm';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { ReturnNotice } from './NoticePanel';
import { scopeKey, feedActions, type Production } from './facts';

type Material = { from_location: string; sku: string; qty: string; uom: string;
  lot?: string; hu?: string; serial?: string };
type Claim = Material & { usable: boolean; piece_id: number };
type Event = { event_no: string; action: string; note?: string; actor: string; qty: string; issued: string; at: string };
type Feed = Material & { task_id: number; task_no: string; remaining: string; state: string; events: Event[] };
const labels = new Map(Object.entries({
  prepare: '分批备料', deliver: '确认送达', handover: '现场交接', consume: '登记消耗',
  return: '退回余料', withdraw: '撤销备料',
}));
const stages = new Map(Object.entries({
  committed: '已安排退回', prepare: '待送达', deliver: '已送达', handover: '已交接', withdraw: '已撤销', done: '已处理完',
}));
const required = [{ required: true, message: '请核实并填写' }];

function identity(item: Material) {
  return [item.lot, item.serial, item.hu].filter(Boolean).join(' / ') || '—';
}

export function FeedPanel({ order, done }: { order: Production; done: () => void }) {
  const { can } = useSession();
  const editable = order.state === 'released' &&
    ['production.write', 'task.execute', 'task.post', 'task.write'].every(p => can(p));
  const { data, loading, error } = useCapabilityRead<{ positions: Claim[]; feeds: Feed[] }>(
    'CAP-PROD-006', scopeKey(order));
  if (error) return <Alert type="error" message={error} />;
  if (loading || !data) return <Typography.Text>正在核对工单预占和现场记录…</Typography.Text>;

  function operation(action: string, item: Claim | Feed) {
    if (!editable || (action === 'prepare' && order.stopped)) return null;
    const title = labels.get(action)!;
    const destination = action === 'return' ? item.from_location : order.location;
    const amount = 'remaining' in item ? item.remaining : item.qty;
    const partial = ['prepare', 'consume', 'return'].includes(action);
    const move = ['deliver', 'return'].includes(action);
    return <OperationForm key={action} capabilityId="CAP-PROD-005" clearOnClose title={title} buttonLabel={title}
      buttonProps={{ size: 'small', danger: action === 'withdraw' }} onDone={done}
      base={{ action, ...scopeKey(order), ...('task_id' in item ? { task_id: item.task_id } : { piece_id: item.piece_id }),
        ...(partial ? {} : { qty: amount }) }}
      description={<Space direction="vertical">
        <Typography.Text>{order.order_no} · {item.sku} · {amount} {item.uom} · {identity(item)}</Typography.Text>
        {move && <Typography.Text>应到位置 {destination}，请以现场实物为准。</Typography.Text>}
        {action === 'return' && <Typography.Text>仅退回经现场核实完好的原单占用，部分退回按散件交接。异常请先隔离处理。</Typography.Text>}
        <Typography.Text>{order.custody === 'mes'
          ? '交接即转出仓储库存，消耗仅记录制造系统反馈。' : '交接后保留在手和预占，实际消耗才扣账。'}</Typography.Text>
      </Space>}
      fields={[
        { name: 'event_no', label: '现场凭据号', rules: required, help: '每次实际作业使用唯一凭据，结果未知时核对原凭据。' },
        ...(partial ? [{ name: 'qty', label: '本次数量', initialValue: amount, rules: required }] : []),
        ...(move ? [{ name: 'destination', label: '实扫库位', rules: required }] : []),
        ...(item.serial && !['prepare', 'withdraw'].includes(action)
          ? [{ name: 'serial', label: '实扫序列号', rules: required }] : []),
        ...(['withdraw', 'return'].includes(action) ? [{ name: 'note', label: '处理原因', rules: required }] : []),
      ]} />;
  }

  const paging = { pageSize: 6, hideOnSinglePage: true };
  return <Card size="small" title="备料与线边交接">
    <Table<Claim> rowKey="piece_id" size="small" pagination={paging} dataSource={data.positions}
      locale={{ emptyText: '无待备占用' }} columns={[
        { title: '物料', dataIndex: 'sku' }, { title: '来源库位', dataIndex: 'from_location' },
        { title: '批次 / 序列号 / 容器', render: (_, item) => identity(item) },
        { title: '待备量', render: (_, item) => item.qty + ' ' + item.uom },
        { title: '操作', render: (_, item) => item.usable ? operation('prepare', item) : <Tag color="orange">受阻</Tag> },
      ]} />
    <Table<Feed> rowKey="task_id" size="small" pagination={paging} dataSource={data.feeds}
      locale={{ emptyText: '尚无备料记录' }} expandable={{ expandedRowRender: item =>
        <Table<Event> size="small" rowKey="event_no" dataSource={item.events} pagination={paging}
          columns={[
            { title: '现场凭据', dataIndex: 'event_no' },
            { title: '作业', render: (_, e) => labels.get(e.action) },
            { title: '实际量', dataIndex: 'qty' }, { title: '本次出账', dataIndex: 'issued' },
            { title: '经办人', dataIndex: 'actor' },
            { title: '登记时间', render: (_, e) => new Date(e.at).toLocaleString() },
            { title: '原因', dataIndex: 'note' },
          ]} /> }}
      columns={[
        { title: '备料任务', dataIndex: 'task_no' },
        { title: '物料', render: (_, item) => <>{item.sku}<br />{identity(item)}</> },
        { title: '来源', dataIndex: 'from_location' },
        { title: '进度', render: (_, item) => <Tag>{stages.get(item.state)}</Tag> },
        { title: '待处理 / 备料', render: (_, item) => item.remaining + ' / ' + item.qty + ' ' + item.uom },
        { title: '现场操作', render: (_, item) => <Space wrap>
          {feedActions(item.state, order.custody, order.stopped).map(action => operation(action, item))}
          {item.state === 'handover' && order.custody === 'mes' && order.state === 'released' &&
            <ReturnNotice order={order} task={item.task_id} qty={item.remaining} done={done} />}
        </Space> },
      ]} />
  </Card>;
}
