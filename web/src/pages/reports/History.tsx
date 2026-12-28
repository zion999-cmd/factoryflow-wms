import { Alert, Button, Card, DatePicker, Input, InputNumber, Segmented, Select, Space, Table, Typography } from 'antd';
import dayjs, { type Dayjs } from 'dayjs';
import { useEffect, useRef, useState } from 'react';
import { useSession } from '../../app/session-context';
import { invokeRead } from '../../api/commands';
import { describeError } from '../../api/errors';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { MaterialProfile } from './MaterialProfile';
import { csvCell, fullRange, headings, renderFact, type Fact, type Result, type View } from './historyFacts';

const dimensions = { category: '分类', zone: '库区', location: '库位', lot: '批次', serial: '序列号', hu: '装载单元', carrier: '载具' };
const states = { near: '临期', expired: '过期', undated: '无效期记录', blocked: '批次锁定', transit: '在途',
  reserved: '有预占', held: '有冻结', loose: '散件', packed: '已装载' };
const quality = { AVAILABLE: '可用', QUARANTINE: '待检', BLOCKED: '冻结', SCRAPPED: '报废' };
const options = (values: Record<string, string>) => Object.entries(values).map(([value, label]) => ({ value, label }));
const choices = [
  { label: '库存健康', value: 'health' },
  { label: '收发存与库龄', value: 'sku' }, { label: '库位与身份', value: 'position' },
  { label: '期间流水', value: 'flow' }, { label: '实耗趋势', value: 'consume' },
];
const grains = ['day', 'week', 'month', 'quarter', 'year'].map((value, i) =>
  ({ value, label: ['日', '周', '月', '季', '年'][i] }));
const body: Record<View, string> = {
  health: '按仓库业务日和正余额查询，今天到期仍属临期。仅显示当前绑定。质量可用不保证可分配，冻结与预占可能交叉。',
  sku: 'ABC 按本仓同货主同单位净流出量分级，同量同级。期初期末均有货、期间无净流出时提示核查呆滞。同仓移动按每次过账抵销。跨切换期间单列期内建账，原账期初、周转和来源不明的剩余库存库龄显示未知。周转为期间流出除以期初期末平均库存。库龄以仓级净入账先入先出模拟，不代表实际生产日期。',
  position: '仓内移动在来源位与目标位分别计出和入。库位、批次、装载单元显示当前可核实的标识。历史预占和冻结量未知。',
  flow: '变动取自库存流水。正数流入，负数流出。相同过账凭据可核对移位的两侧。',
  consume: '按 UTC 自然期间统计实际消耗，周一起算。领料、送达和制造接管均不视作消耗。未收到记录的期间不推断为零。',
};

export function History() {
  const { scope, can, canAll } = useSession();
  const [owner, selectOwner] = useState<number | null>(scope.ownerId);
  const [product, choose] = useState<{ id: number; code: string } | null>(null);
  const [view, change] = useState<View>('sku');
  const [interval, group] = useState('day');
  const [since, from] = useState<Dayjs>(() => dayjs().subtract(30, 'day').startOf('day'));
  const [until, to] = useState<Dayjs | null>(null);
  const [cut, fixCut] = useState<string>();
  const [revision, refresh] = useState(0);
  const [filters, update] = useState<Record<string, string | number | undefined>>({});
  const set = (key: string, value?: string | number) => update(old => ({ ...old, [key]: value }));
  const filter = { warehouse_id: scope.warehouseId, owner_id: owner, product_id: product?.id,
    ...(view === 'health' ? filters : { since: since.toISOString(), until: cut ?? until?.toISOString(),
      ...(view === 'consume' ? { interval } : { view }) }) };
  return <Card size="small" title="按记账时点核查库存与实际消耗">
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <Space wrap>
        <ObjectPicker kind="owner" placeholder="选择统计货主" value={owner} disabled={!!scope.ownerId}
          onChange={id => { selectOwner(id); choose(null); }} />
        <ObjectPicker key={owner ?? 'empty'} kind="product" placeholder="全部物料" disabled={!owner}
          ownerId={owner} value={product?.id} currentObject={product ?? undefined}
          onChange={(_, item) => choose(item ? { id: item.id, code: item.code } : null)} />
        {view !== 'health' && <><DatePicker value={since} showTime allowClear={false} onChange={value => { fixCut(undefined); if (value) from(value); }} />
        至
        <DatePicker value={until} showTime placeholder="当前时刻" onChange={v => { fixCut(undefined); to(v); }} /></>}
        <Button onClick={() => { fixCut(undefined); refresh(n => n + 1); }}>重新查询</Button>
        {scope.warehouseId && owner && product && canAll(['stock.read', 'production.read', 'task.read', 'inbound.read', 'outbound.read']) &&
          <MaterialProfile key={product.id} filter={{ warehouse_id: scope.warehouseId, owner_id: owner, product_id: product.id }}
            jump={v => { update({}); fixCut(undefined); refresh(n => n + 1); change(v); }} />}
      </Space>
      <Space wrap>
        <Segmented value={view} options={choices.filter(o => o.value !== 'consume' || can('production.read'))}
          onChange={v => change(v as View)} />
        {view === 'consume' && <Select options={grains} value={interval} onChange={group} style={{ width: 84 }} />}
      </Space>
      {view === 'health' && <Space wrap>
        <Select allowClear placeholder="全部状态" style={{ width: 140 }} value={filters.state} options={options(states)}
          onChange={v => set('state', v)} />
        {filters.state === 'near' && <>剩余天数不超过<InputNumber min={0} max={3650} precision={0}
          value={Number(filters.days ?? 30)} onChange={v => set('days', v ?? 30)} /></>}
        <Select allowClear placeholder="全部质量" style={{ width: 140 }} value={filters.quality} options={options(quality)}
          onChange={v => set('quality', v)} />
        {Object.entries(dimensions).map(([key, title]) => <Input key={key} allowClear placeholder={title + '精确匹配'}
          value={filters[key] ?? ''} onChange={e => set(key, e.target.value || undefined)} style={{ width: 155 }} />)}
        <Button onClick={() => update({})}>清空健康筛选</Button>
      </Space>}
      <Typography.Text type="secondary">{body[view]}</Typography.Text>
      {!scope.warehouseId || !owner ? <Alert showIcon message="请明确选择一个仓库和货主。" /> :
        <HistoryRows key={JSON.stringify([revision, filter])} view={view} filter={filter}
          drill={(row, end) => { fixCut(end); choose({ id: row.product_id, code: row.sku }); change(view === 'sku' ? 'position' : 'flow'); }} />}
    </Space>
  </Card>;
}

function HistoryRows({ view, filter, drill }: {
  view: View; filter: Record<string, unknown>; drill: (row: Fact, until: string) => void;
}) {
  const { token } = useSession();
  const cap = view === 'health' ? 'CAP-RPT-015' : view === 'consume' ? 'CAP-RPT-003' : 'CAP-RPT-002';
  const size = 30;
  const [page, go] = useState({ offset: 0 } as { offset: number; until?: string; snapshot?: string });
  const adapt = (raw: unknown): Result => {
    if (view !== 'health') return raw as Result;
    const r = raw as Pick<Result, 'snapshot' | 'rows' | 'total'> & { business_date: string };
    return { ...r, view, since: r.business_date, until: r.business_date };
  };
  const { data, error, loading } = useCapabilityRead<Result>(cap, { ...filter, ...page, limit: size }, adapt);
  const columns = headings(view);
  const [exporting, working] = useState(false);
  const [failed, fail] = useState('');
  const live = useRef(false);
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);
  const download = async () => {
    if (!data) return;
    working(true);
    fail('');
    try {
      const rows = await fullRange(data, async offset => {
        if (!live.current) throw new Error('范围已切换');
        return adapt((await invokeRead<Result>(token, cap, { ...filter, offset, limit: 200,
          snapshot: data.snapshot, until: view === 'health' ? undefined : data.until })).result);
      });
      if (!live.current) return;
      const csv = [columns.map(c => c.title), ...rows.map(row => columns.map(c => renderFact(row, c.key)))]
        .map(cells => cells.map(csvCell).join(',')).join('\r\n');
      const link = document.createElement('a');
      link.href = URL.createObjectURL(new Blob(['\uFEFF', csv], { type: 'text/csv;charset=utf-8' }));
      link.download = (choices.find(c => c.value === view)?.label ?? '库存') + '-' + data.until.slice(0, 10) + '.csv';
      link.click();
      URL.revokeObjectURL(link.href);
    } catch (cause) { fail(describeError(cause)); }
    finally { working(false); }
  };
  return <>
    {error && <Alert type="error" message={error} />}
    {failed && <Alert type="error" message={failed} />}
    {data && <Space wrap>
      <Typography.Text>共 {data.total} 行，{view === 'health' ? '业务日 ' + data.until : '含起点，不含截止 ' + dayjs(data.until).format('YYYY-MM-DD HH:mm:ss Z')}</Typography.Text>
      <Button disabled={!data.total || loading} loading={exporting} onClick={() => void download()}>导出全部明细</Button>
    </Space>}
    <Table size="small" loading={loading} dataSource={(loading ? [] : data?.rows ?? []).map((r, i) => ({ ...r, key: i }))}
      scroll={{ x: 'max-content' }}
      locale={{ emptyText: error ? '查询未完成' : '所选范围内无可核实的记录' }}
      pagination={{ current: page.offset / size + 1, total: data?.total, pageSize: size, showSizeChanger: false,
        disabled: loading, onChange: index => go({ offset: (index - 1) * size, until: view === 'health' ? undefined : data?.until, snapshot: data?.snapshot }) }}
      columns={[...columns.map(c => ({ ...c, render: (_: unknown, row: Fact) => renderFact(row, c.key) })),
        ...(['sku', 'position'].includes(view) ? [{ title: '核对', key: 'detail', fixed: 'right' as const,
          render: (_: unknown, row: Fact) => <Button type="link" size="small" onClick={() => data && drill(row, data.until)}>
            {view === 'sku' ? '查看库位' : '物料流水'}</Button> }] : [])]} />
  </>;
}
