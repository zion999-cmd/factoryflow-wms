import { Alert, Button, Card, Checkbox, Descriptions, Input, Segmented, Space, Table, Typography } from 'antd';
import { useState } from 'react';
import { useSession } from '../../app/session-context';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { Materials } from '../production/Materials';
import { type Material } from '../production/facts';
import { type Line, type Projection, demands, readiness, kinds } from './supplyFacts';

function time(at?: string | null) {
  return at ? new Date(at).toLocaleString() : '未知';
}

export function Supply() {
  const { scope } = useSession();
  const [owner, setOwner] = useState(scope.ownerId);
  const [customer, setCustomer] = useState(true);
  const [expanded, expand] = useState(false);
  const [due, setDue] = useState('');
  const [finished, finish] = useState<Material[]>([{ qty: '' }]);
  const [lines, change] = useState<Material[]>([{ qty: '' }]);
  const [request, set] = useState<{ payload: Record<string, unknown> }>();
  const [error, fail] = useState('');
  const clear = () => { set(undefined); fail(''); };
  const run = () => {
    clear();
    try {
      set({ payload: { warehouse_id: scope.warehouseId, owner_id: owner, kind: customer ? 'customer' : 'production',
        ...(customer ? { finished: demands(finished)[0] } : {}),
        required_at: new Date(due).toISOString(), lines: customer && !expanded ? [] : demands(lines) } });
    } catch { fail('请核对物料、数量、情景安全线和时间。'); }
  };
  const [version, refresh] = useState(0);
  return <Space direction="vertical" size="middle" style={{ width: '100%' }}>
    <Space wrap>
      <Segmented options={['突发客户订单', '突发生产需求']} onChange={v => { setCustomer(v === '突发客户订单'); clear(); }} />
      <ObjectPicker kind="owner" value={owner} placeholder="选择货主" disabled={!!scope.ownerId}
        onChange={id => { setOwner(id); finish([{ qty: '' }]); change([{ qty: '' }]); clear(); }} />
      <label>需求时刻（本地） <Input type="datetime-local" value={due}
        onChange={e => { setDue(e.target.value); clear(); }} /></label>
    </Space>
    {customer && <>
      <Typography.Text strong>成品需求</Typography.Text>
      <Materials owner={owner} single safety value={finished} onChange={v => { finish(v); clear(); }} />
      <Checkbox checked={expanded} onChange={e => { expand(e.target.checked); clear(); }}>
        已取得待补成品对应的展开用料
      </Checkbox>
    </>}
    {(!customer || expanded) && <>
      <Typography.Text strong>展开物料需求</Typography.Text>
      <Materials owner={owner} safety value={lines} onChange={v => { change(v); clear(); }} />
    </>}
    <Typography.Text type="secondary">安全线只用于这次测算。保留原需求，分析插单影响，不预占、不更改承诺。</Typography.Text>
    <Button type="primary" disabled={!scope.warehouseId || !owner || !due}
      onClick={() => { refresh(v => v + 1); run(); }}>只读测算</Button>
    {error && <Alert type="error" message={error} />}
    {request && <Result key={version} payload={request.payload} />}
  </Space>;
}

function Result({ payload }: { payload: Record<string, unknown> }) {
  const { data, error, loading } = useCapabilityRead<Projection>('CAP-RPT-004', payload);
  if (!data) return error ? <Alert type="error" message={error} /> : <Card loading={loading} />;
  return <Space direction="vertical" size="middle" style={{ width: '100%' }}>
    <Alert type="info" message={readiness(data.materials_ready)}
      description={<>测算于 {time(data.as_of)}，需求截至 {time(data.required_at)}。
        假定预约到货按时合格入库，物料预计齐套时间为 {time(data.estimated_material_at)}。
        缺少生产计划和产能依据，成品交期未知。特殊批次和任务约束请在正式下达时复核。</>} />
    {data.rows.map((row, i) => <Details key={row.sku} row={row} finished={!i && data.kind === 'customer'} />)}
  </Space>;
}

function Details({ row: r, finished }: { row: Line; finished: boolean }) {
  const summary = [
    ['实际在库', r.physical], ['在途', r.transit], ['预占', r.reserved], ['当前可分配', r.available],
    ['需用前失效', r.expires_before_need], ['销售未占用', r.sales], ['生产未占用', r.production],
    ['原需求缺口', r.prior_gap], ['保留原需求后可用', r.remaining], [finished ? '待补成品' : '物料缺口', r.gap],
    ['若优先插单挤占量', r.at_risk_if_prioritised], ['预约兑现后新增缺口', r.protected_gap],
    ['期内预约', r.scheduled], ['期内预告', r.expected], ['延误', r.delayed], ['后期或未定', r.later_or_unknown],
    ['情景安全线', r.safety ?? '未设置'], ['首次触线', r.safety == null ? '—' : r.safety_at ? time(r.safety_at) : '期内未触线'],
    ['首次预计短缺', r.shortage_at ? time(r.shortage_at) : '期内未短缺'], ['预计满足', time(r.sufficient_at)],
    ['近30日实耗（' + r.consumption_events + '次）', r.consumed], ['按实耗估算保障天数', r.coverage_days],
    ['近90日到货周期（天，' + r.receipts + ' 车次）', r.lead_days], ['平均到货偏差（小时，' + r.notices + ' 次）', r.deviation_hours],
  ];
  const fields = [['原预计结余', 'original'], ['预约', 'scheduled'], ['预告', 'expected'], ['销售', 'sales'],
    ['生产', 'production'], ['新增', 'scenario'], ['插单后结余', 'projected'], ['若预告也兑现', 'with_forecast']];
  return <Card size="small" title={(finished ? '成品 ' : '物料 ') + r.sku + ' · 需求 ' + r.qty + ' ' + r.uom}>
    <Descriptions size="small" bordered column={{ xs: 1, sm: 2, md: 2, lg: 3, xl: 4, xxl: 4 }}
      items={summary.map(([label, v]) => ({ key: label!, label, children: v ?? '数据不足' }))} />
    <Typography.Title level={5}>分时结余（{r.uom}）</Typography.Title>
    <Typography.Paragraph>从满足需用效期的可分配量起算。原需求按期扣入，逾期和无日期的需求前置，调拨单列。
      若有缺口，请先核对占用和延误，再评估补料或调拨。</Typography.Paragraph>
    <Table size="small" rowKey="at" dataSource={r.curve} pagination={{ pageSize: 10, hideOnSinglePage: true }}
      scroll={{ x: 900 }} columns={[{ title: '时刻', dataIndex: 'at', render: time },
        ...fields.map(([title, key]) => ({ title, dataIndex: key, render: (v?: string) => v ?? '0' }))]} />
    <Typography.Title level={5}>原始单据与占用</Typography.Title>
    <Table size="small" rowKey={s => [s.kind, s.number, s.line, s.notice].join('/')} dataSource={r.sources}
      locale={{ emptyText: '授权内未查到相关未结单据' }} pagination={{ pageSize: 10, hideOnSinglePage: true }}
      scroll={{ x: 900 }} columns={[
        { title: '业务', dataIndex: 'kind', render: k => kinds.get(k) ?? '其他' },
        { title: '单据', dataIndex: 'number' }, { title: '行号', dataIndex: 'line' }, { title: '到货通知', dataIndex: 'notice' },
        { title: '时间', dataIndex: 'at', render: time },
        { title: '优先级', dataIndex: 'priority', render: p => !p ? '—' : p === 'urgent' ? '紧急' : '普通' },
        { title: '已占用', dataIndex: 'held' }, { title: '未占用需求或供应量', dataIndex: 'qty' },
      ]} />
  </Card>;
}
