import type { Dayjs } from 'dayjs';
import { stateLabel } from '../../components/StatusTag';
import { Alert, Button, Card, Collapse, DatePicker, Form, Input, InputNumber, Select, Space, Table, Tag, Typography } from 'antd';
import { useState, type ReactNode } from 'react';
import { useSession } from '../../app/session-context';
import { Quantity } from '../../components/Quantity';
import { StatusTag } from '../../components/StatusTag';
import { OperationForm } from '../../components/console/OperationForm';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { duration, followUpReasons, reasonOptions } from './fulfilmentLabels';

type Entry = { at: string; actor: string; reason: string; note: string; revision: number };
type Row = {
  order_id: number; order_no: string; warehouse: string; owner: string; sku: string; line_no: number;
  uom: string; state: string; priority: string; promised_at: string | null; overdue: boolean | null;
  waived: string; qty: string; shipped: string; remaining: string; unallocated: string; awaiting_reservation: string;
  reserved: string; unpicked: string; staged: string; packed: string; first_reserved_at: string | null;
  last_reserved_at: string | null; held_since: string | null; held_seconds: number | null;
  review_ceiling: string; other_unallocated: string; awaiting_approval: boolean; reason: string | null; responsible: string | null;
  revision: number; history: Entry[]; live: boolean; incomplete_terminal: boolean;
};
type Result = { rows: Row[]; total: number; as_of: string };
const local = (at: string | null) => at ? new Date(at).toLocaleString() : '未知';
export const priorities = [{ value: 'normal', label: '普通' }, { value: 'urgent', label: '紧急' }];

function FollowUp({ row, refresh }: { row: Row; refresh: () => void }) {
  const { can } = useSession();
  return <Space direction="vertical" style={{ width: '100%' }}>
    <Space wrap size="large">
      <span>首次预占 {local(row.first_reserved_at)}</span>
      <span>最近预占 {local(row.last_reserved_at)}</span>
      <span>当前最早占用 {row.held_since ? local(row.held_since) : '无'}</span>
      <span>可评估的重叠上限 <Quantity value={row.review_ceiling} uom={row.uom} /></span>
      <span>其他订单待分配 <Quantity value={row.other_unallocated} uom={row.uom} /></span>
    </Space>
    <Typography.Text type="secondary">上限取预占未拣与其他订单缺口的较小值，仅限同仓、同货主、同物料和同单位。须另核实批次、质量和作业约束，不代表允许释放。跟进记录适用于整张出库单。</Typography.Text>
    {row.history.map(item => <div key={item.revision}>
      {local(item.at)} · {item.actor} <Tag>{followUpReasons[item.reason]}</Tag>{item.note}
    </div>)}
    {!row.history.length && <Typography.Text type="secondary">暂未登记原因</Typography.Text>}
    {row.live && can('outbound.write') && <OperationForm key={row.revision} capabilityId="CAP-OUT-016"
      title={'跟进出库单 ' + row.order_no} buttonLabel="登记跟进" buttonProps={{ size: 'small' }}
      description="由当前账号跟进，保留历次处理记录。解除原因不释放库存。"
      base={{ order_id: row.order_id, revision: row.revision }} onDone={refresh}
      fields={[
        { name: 'reason', label: '未发原因或处理结果', rules: [{ required: true, message: '请选择原因或结果' }],
          render: () => <Select options={reasonOptions(row.reason)} /> },
        { name: 'note', label: '核实依据与处理说明', rules: [{ required: true, message: '请填写核实依据' }],
          render: () => <Input.TextArea maxLength={500} showCount /> },
      ]} />}
  </Space>;
}

export function Fulfilment({ detail, states }: { states: string[]; detail: (id: number, close: () => void, reload: () => void) => ReactNode }) {
  const { scope } = useSession();
  const [filter, setFilter] = useState<Record<string, unknown>>({ view: 'open' });
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<number>();
  const { data, error, loading, reload } = useCapabilityRead<Result>('CAP-OUT-015', {
    ...filter, warehouse_id: scope.warehouseId ?? undefined, owner_id: scope.ownerId ?? undefined,
    limit: 20, offset: (page - 1) * 20,
  });
  return <Card size="small" title="出库履约与占用" extra={<Button size="small" onClick={reload}>刷新</Button>}>
    <Space direction="vertical" style={{ width: '100%' }} size="middle">
      <Form layout="inline" initialValues={{ view: 'open' }} style={{ rowGap: 8 }}
        onFinish={({ range, ...values }) => {
          const dates = range as [Dayjs, Dayjs] | undefined;
          setPage(1);
          setFilter({ ...values, held_hours: values.held_hours ?? undefined,
            promised_from: dates?.[0].startOf('day').toISOString(),
            promised_before: dates?.[1].startOf('day').add(1, 'day').toISOString(),
            search: values.search?.trim() || undefined });
        }}>
        <Form.Item name="search"><Input allowClear placeholder="单号 / 客户参考 / 物料" maxLength={64} /></Form.Item>
        <Form.Item name="view"><Select style={{ width: 150 }} options={[
          { value: 'open', label: '未发完' }, { value: 'late', label: '逾期未发完' },
          { value: 'unknown', label: '交期未知且未发完' }, { value: 'all', label: '全部记录' }]} /></Form.Item>
        <Form.Item name="priority"><Select allowClear options={priorities} placeholder="优先级" style={{ width: 105 }} /></Form.Item>
        <Form.Item name="status"><Select allowClear placeholder="单据状态" style={{ width: 130 }}
          options={states.map(value => ({ value, label: value === 'open' ? '待分配' : stateLabel(value) }))} /></Form.Item>
        <Form.Item name="range" label="承诺发运"><DatePicker.RangePicker /></Form.Item>
        <Form.Item name="held_hours" label="至少占用"><InputNumber min={0} max={876000} precision={0}
          placeholder="不限" addonAfter="小时" style={{ width: 142 }} /></Form.Item>
        <Button type="primary" htmlType="submit">查询履约</Button>
      </Form>
      {error && <Alert type="error" message={error} />}
      <Typography.Text type="secondary">
        {data && '截至 ' + local(data.as_of) + '。'}实际预占包含已拣未发，已装未发计入已拣未发。展开订单行查看历史并登记原因。
      </Typography.Text>
      <Table<Row> size="small" rowKey={r => r.order_id + '-' + r.line_no} scroll={{ x: 'max-content' }}
        dataSource={loading ? [] : data?.rows} loading={loading}
        expandable={{ expandedRowRender: row => <FollowUp row={row} refresh={reload} /> }}
        pagination={{ current: page, pageSize: 20, total: data?.total, onChange: setPage, showSizeChanger: false,
          showTotal: n => '共 ' + n + ' 行' }}
        columns={[
          { title: '出库单 / 行', fixed: 'left', render: (_, r) => <div>
            <Button type="link" size="small" onClick={() => setSelected(r.order_id)}>{r.order_no}</Button> · {r.line_no}
            <div>{r.priority === 'urgent' && <Tag color="red">紧急</Tag>}<StatusTag state={r.state} />
              {r.awaiting_approval && <Tag>待审批</Tag>}
              {Number(r.waived) > 0 && <Tag>已终止 <Quantity value={r.waived} uom={r.uom} /></Tag>}{r.incomplete_terminal && <Tag color="red">已完结但未发足，请核查</Tag>}</div>
          </div> },
          { title: '物料 / 单位', render: (_, r) => <>{r.sku} · {r.uom}<div>{r.warehouse} / {r.owner}</div></> },
          { title: '承诺发运', render: (_, r) => <>{local(r.promised_at)}{r.overdue && <div><Tag color="red">逾期</Tag></div>}</> },
          { title: '未发原因 / 跟进人', render: (_, r) => r.reason ?
            <>{followUpReasons[r.reason]}<div>{r.responsible}</div></> : r.live ? '未知' : '—' },
          { title: '持续占用', render: (_, r) => duration(r.held_seconds) },
          ...([['需求', 'qty'], ['已发', 'shipped'], ['待发', 'remaining'], ['未分配', 'unallocated'],
            ['待预占', 'awaiting_reservation'], ['实际预占', 'reserved'], ['预占未拣', 'unpicked'],
            ['已拣未发', 'staged'], ['已装未发', 'packed']] as const).map(([title, key]) => ({
            title, dataIndex: key, align: 'right' as const, render: (value: string) => <Quantity value={value} />,
          })),
        ]} />
      <Collapse size="small" items={[{ key: 'terms', label: '如何核对待发数量', children:
        '待发按未结束订单行的需求减已发计算，等于未分配、待预占与实际预占之和。已取消的需求不再计入。无交期的订单不判定逾期。' }]} />
    </Space>
    {selected && detail(selected, () => setSelected(undefined), reload)}
  </Card>;
}
