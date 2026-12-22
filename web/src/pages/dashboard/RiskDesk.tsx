import { Alert, Button, Card, Drawer, Select, Space, Table, Tag, Typography } from 'antd';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { books } from '../reports/metricBooks';
import { Metrics } from '../reports/Metrics';
import { useSession } from '../../app/session-context';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { allowedDesks, read, status, type Area, type Case, type Rows, type Topic } from './riskCatalog';

export function OwnerChoice({ owner, change }: { owner: number | null; change: (id: number | null) => void }) {
  const { scope, can, owners } = useSession();
  return can('stock.read') ?
    <ObjectPicker kind="owner" value={owner} disabled={!!scope.ownerId} placeholder="选择关注货主" onChange={change} /> :
    <Select showSearch optionFilterProp="label" value={owner} placeholder="选择关注货主" disabled={!!scope.ownerId}
      style={{ width: 210 }} onChange={change} options={owners.map(o => ({ value: o.id, label: o.code + ' ' + o.name }))} />;
}

const views = [
  ['生产主管', 'production', 'sku', '工单供料与领用'],
  ['生产主管', 'returns', 'sku', '退料与成品接收'],
  ['仓库主管', 'inbound', 'state', '入库进度'],
  ['仓库主管', 'outbound', 'state', '出库进度'],
  ['仓库主管', 'tasks', 'person', '人员效率'],
  ['库存管理员', 'accuracy', 'stage', '盘点差异与准确率'],
  ['班组长', 'tasks', 'person', '今日人员负荷'],
  ['班组长', 'tasks', 'state', '今日作业进度'],
  ['质量人员', 'quality', 'state', '质量处置与放行'],
  ['质量人员', 'loss', 'stage', '异常环节与核销'],
  ['企业管理者', 'production', 'sku', '物料保障'],
  ['企业管理者', 'outbound', 'state', '履约表现'],
  ['企业管理者', 'tasks', 'category', '作业效率'],
].map(([role, topic, group, label]) => ({ role, topic: topic!, group: group!, label: label!, today: role === '班组长' }));

export function RiskDesk() {
  const { session, can, canAll, scope } = useSession();
  const roles = allowedDesks(canAll);
  const preference = 'ffwms-desk-' + session?.principal_id;
  const [selected, choose] = useState(() => { try { return localStorage.getItem(preference); } catch { return null; } });
  const [view, inspect] = useState<typeof views[number]>();
  const [owner, change] = useState(scope.ownerId);
  const active = roles.find(r => r.label === selected) ?? roles[0];
  if (!active) return null;
  return <Card size="small" title="岗位关注" style={{ marginBottom: 16 }}>
    <Space direction="vertical" style={{ width: '100%' }}>
      <Space wrap>
        <Select aria-label="关注岗位" value={active.label} options={roles} style={{ width: 185 }}
          onChange={v => { choose(v); try { localStorage.setItem(preference, v); } catch { /* 仅本次 */ } }} />
        {active.entries.length > 0 && <OwnerChoice owner={owner} change={change} />}
        {active.entries.length > 0 && <Link to="/reports">期间指标与趋势</Link>}
        {views.filter(v => v.role === active.label && books.some(b => b.value === v.topic && canAll(b.permissions)))
          .map(v => <Button size="small" key={v.label} disabled={!scope.warehouseId || !owner}
            onClick={() => inspect(v)}>{v.label}</Button>)}
        {can('alert.read') && <Link to="/alerts">进入预警中心</Link>}
      </Space>
      {active.label === '实施及系统管理员' && <Space>
        {can('masterdata.read') && <Link to="/config/onboarding">初始化与配置核对</Link>}
        {can('admin.identity') && <Link to="/admin">岗位与授权核查</Link>}
        {can('integration.read') && <Link to="/integration">集成中心</Link>}
      </Space>}
      {active.entries.length > 0 && <>
        <Space wrap>{active.entries.map(t => <Link key={t.value} to={can('alert.read') ?
          '/alerts?kind=' + t.value + (owner ? '&owner=' + owner : '') : t.path}>{t.label}</Link>)}</Space>
        {!can('alert.read') ? <Typography.Text type="secondary">仅可前往授权业务页，未开通预警待办。</Typography.Text>
          : scope.warehouseId && owner ? <Queue key={active.label + '-' + owner} entries={active.entries}
            area={{ warehouse_id: scope.warehouseId, owner_id: owner }} /> : <Alert message="请选择仓库和货主查看责任待办。" />}
      </>}
    </Space>
    <Drawer open={!!view} onClose={() => inspect(undefined)} title={view?.label} width="90%">
      {view && <Metrics preset={{ ...view, owner }} />}
    </Drawer>
  </Card>;
}

export function Queue({ area, entries }: { area: Area; entries: Topic[] }) {
  const [offset, page] = useState(0);
  const [mine, setMine] = useState(true);
  const size = 8;
  const query = { ...area, action: 'queue', kind: entries[0]!.value, topics: entries.slice(1).map(t => t.value), mine,
    offset, limit: size };
  const { data, loading, error, reload } = useCapabilityRead<Rows<Case>>(read, query);
  const topic = (row: Case) => entries.find(t => t.value === row.kind);
  return <>
    <Space wrap>
      <Select value={mine ? 'mine' : 'all'} style={{ width: 150 }} options={[{ value: 'mine', label: '我的待办' },
        { value: 'all', label: '范围内全部' }]} onChange={v => { setMine(v === 'mine'); page(0); }} />
      <Button loading={loading} onClick={() => void reload()}>刷新待办</Button>
      <Typography.Text type="secondary">高风险和最早发现的优先。仅含已检查并通知的事项。</Typography.Text>
    </Space>
    {error && <Alert type="error" message={error} />}
    <Table<Case> rowKey="id" size="small" scroll={{ x: 'max-content' }} loading={loading}
      dataSource={loading ? [] : data?.rows ?? []} pagination={{ total: data?.total, pageSize: size,
        current: offset / size + 1, showSizeChanger: false, onChange: n => page((n - 1) * size) }}
      columns={[
        { title: '风险', render: (_, r) => <><Tag color={r.severity === 'high' ? 'red' : 'gold'}>
          {r.severity === 'high' ? '高' : '普通'}</Tag>{topic(r)?.label}</> },
        { title: '对象', dataIndex: 'reference' }, { title: '依据', dataIndex: 'basis' },
        { title: '责任人', dataIndex: 'assignee' }, { title: '进度', render: (_, r) => status[r.state] },
        { title: '发现时间', render: (_, r) => new Date(r.detected_at).toLocaleString() },
        { title: '操作', render: (_, r) => <Link to={'/alerts?kind=' + r.kind + '&owner=' + area.owner_id +
          (r.product_id ? '&product=' + r.product_id : '') + '&case=' + r.id}>核对处置</Link> },
      ]} />
  </>;
}
