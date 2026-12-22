import { Alert, Button, Card, DatePicker, Input, Select, Space, Table, Typography } from 'antd';
import dayjs from 'dayjs';
import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { useSession } from '../../app/session-context';
import { invokeRead } from '../../api/commands';
import { describeError } from '../../api/errors';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { books, complete, csv, display, matrix, printReport, type Result, type RecordRow } from './metricBooks';

const groups = [
  ['all', '总体'], ['sku', '按物料'], ['state', '按状态'], ['person', '按人员'], ['category', '按类别'],
  ['stage', '环节或差异'], ['detail', '逐笔明细'],
];
const intervals = [['range', '区间合计'], ['day', '按日'], ['week', '按周'], ['month', '按月'], ['quarter', '按季'], ['year', '按年']];
const sorts = [['', '默认顺序'], ['planned', '基数'], ['actual', '实绩'], ['percent', '比例'], ['hours', '耗时']];
const options = (list: string[][]) => list.map(([value, label]) => ({ value: value!, label }));
type Criteria = { topic: string; group: string; interval: string; sort: string; ascending: boolean;
  since: string; until?: string; search: string; product_id?: number };
const initial = (topic: string): Criteria => ({ topic, group: 'all', interval: 'month', sort: '', ascending: false,
  since: dayjs().subtract(30, 'day').startOf('day').toISOString(), search: '' });

type Preset = { topic: string; owner: number | null; group: string; today?: boolean };
export function Metrics({ preset }: { preset?: Preset }) {
  const { session, scope, canAll, can, owners } = useSession();
  const available = books.filter(b => canAll(b.permissions));
  const [owner, select] = useState(scope.ownerId ?? preset?.owner ?? null);
  const [filter, set] = useState(() => {
    if (!preset || !available.some(b => b.value === preset.topic)) return initial(available[0]?.value ?? '');
    const view = initial(preset.topic);
    return { ...view, group: preset.group, interval: 'range',
      since: preset.today ? dayjs().startOf('day').toISOString() : view.since };
  });
  const [revision, reload] = useState(0);
  const [notice, notify] = useState('');
  const storage = JSON.stringify(['ffwms-metrics-v1', session?.principal_id, scope.warehouseId, owner]);
  const { topic, group, interval, since, until, sort, ascending, search } = filter;
  const book = available.find(b => b.value === topic);
  const exchange = topic.startsWith('exchange_');
  const carrier = topic === 'carrier' || topic === 'carrier_pool';
  const materials = !carrier && !exchange && topic !== 'tasks' && topic !== 'review';
  const patch = (changes: Partial<Criteria>) => { set(prev => ({ ...prev, ...changes })); notify(''); };
  const save = () => {
    try {
      localStorage.setItem(storage, JSON.stringify(filter));
      notify('已保存本仓和货主的常用条件。');
    } catch { notify('本机不支持保存查询条件。'); }
  };
  const restore = () => {
    try {
      const value: Criteria = JSON.parse(localStorage.getItem(storage) ?? 'null');
      if (!value || !available.some(b => b.value === value.topic) ||
          !dayjs(value.since).isValid() || (value.until && !dayjs(value.until).isValid()) ||
          typeof value.search !== 'string' || !groups.some(g => g[0] === value.group) ||
          !intervals.some(i => i[0] === value.interval) || !sorts.some(s => s[0] === value.sort)) {
        notify('没有可用的常用条件。'); return;
      }
      set(value);
      reload(n => n + 1);
      notify('已重新按当前权限查询。');
    } catch { notify('无法读取保存的条件。'); }
  };
  const query = { warehouse_id: scope.warehouseId, owner_id: owner, topic, group, interval,
    since, until, sort: sort || undefined, ascending, search: search.trim(), product_id: filter.product_id };
  return <Card size="small">
    <Space direction="vertical" style={{ width: '100%' }} size="middle">
      <Space wrap>
        {preset?.owner ? <Typography.Text>当前关注货主</Typography.Text> : can('stock.read') ? <ObjectPicker kind="owner" value={owner} disabled={!!scope.ownerId} placeholder="选择统计货主"
          onChange={id => { select(id); patch({ product_id: undefined }); }} /> :
          <Select showSearch optionFilterProp="label" value={owner} placeholder="选择统计货主" disabled={!!scope.ownerId}
            style={{ width: 220 }} onChange={id => { select(id); patch({ product_id: undefined }); }}
            options={owners.map(o => ({ value: o.id, label: o.code + ' ' + o.name }))} />}
        <Select aria-label="报表主题" options={available} value={topic} style={{ width: 180 }}
          onChange={v => patch({ topic: v, group: 'all', product_id: undefined, search: '' })} />
        {materials && can('stock.read') && <ObjectPicker kind="product" key={owner ?? 'none'} ownerId={owner} disabled={!owner}
          placeholder="全部物料" value={filter.product_id} onChange={id => patch({ product_id: id ?? undefined })} />}
        <Input allowClear value={search} maxLength={80} style={{ width: 200 }} placeholder={carrier ? (topic === 'carrier' ? '载具、容器或库位' : '载具编号') : exchange ? '来源、消息或单号' : '凭据、人员或物料编码'}
          onChange={e => patch({ search: e.target.value })} />
      </Space>
      <Space wrap>
        <DatePicker showTime allowClear={false} value={dayjs(since)} onChange={d => d && patch({ since: d.toISOString() })} />
        至 <DatePicker showTime placeholder="当前时刻" value={until ? dayjs(until) : null}
          onChange={d => patch({ until: d?.toISOString() })} />
        <Select aria-label="统计期间" value={interval} onChange={v => patch({ interval: v })}
          options={options(intervals)} disabled={group === 'detail'} style={{ width: 110 }} />
        <Select aria-label="分组方式" options={options(groups.map(item => item[0] === 'stage' && carrier ? ['stage', '按容器'] : item).filter(([key]) =>
          (materials || key !== 'sku') && (key !== 'stage' || exchange || ['accuracy', 'loss', 'carrier'].includes(topic)) &&
          (key !== 'person' || !carrier && !exchange && !['receipt', 'customer', 'supplier', 'production'].includes(topic))))}
          value={group} onChange={v => patch({ group: v })} style={{ width: 145 }} />
        <Select aria-label="排序依据" options={options(sorts)} value={sort} onChange={v => patch({ sort: v })} style={{ width: 115 }} />
        <Button onClick={() => patch({ ascending: !ascending })}>{ascending ? '升序' : '降序'}</Button>
        <Button onClick={() => reload(n => n + 1)}>重新查询</Button>
        <Button disabled={!owner || !scope.warehouseId} onClick={save}>保存常用条件</Button>
        <Button disabled={!owner || !scope.warehouseId} onClick={restore}>读取常用条件</Button>
      </Space>
      {notice && <Typography.Text>{notice}</Typography.Text>}
      {scope.warehouseId && owner && book
        ? <Rows key={JSON.stringify([revision, query])} filter={query} cid={book.cid} />
        : <Alert message="请先选择仓库、货主和有权查询的报表。" />}
    </Space>
  </Card>;
}

function Rows({ filter, cid }: { filter: Record<string, unknown>; cid: string }) {
  const { token } = useSession();
  const [offset, setOffset] = useState(0);
  const [drill, setDrill] = useState<RecordRow>();
  const [busy, setBusy] = useState(false);
  const [failure, warn] = useState('');
  const [version, setVersion] = useState<{ until: string; snapshot: string }>();
  const active = useRef(true);
  useEffect(() => { active.current = true; return () => { active.current = false; }; }, []);
  const body = { ...filter, ...version, drill, offset, limit: 25 };
  const { data, error, loading } = useCapabilityRead<Result>(cid, body);
  if (error) return <Alert type="error" message={error} />;
  if (!data || loading) return <Card loading />;
  const { info, dimensions, columns } = data;
  const fixed = { until: data.until, snapshot: data.snapshot };
  const exportAll = async (mode: 'csv' | 'xlsx' | 'print') => {
    warn(''); setBusy(true);
    try {
      const read = async (start: number) => {
        if (!active.current) throw new Error('查询条件已变化');
        const response = await invokeRead<Result>(token, cid, { ...body, ...fixed, offset: start, limit: 200, xlsx: mode === 'xlsx' });
        if (!active.current) throw new Error('查询条件已变化');
        return response.result;
      };
      let blob: Blob;
      if (mode === 'xlsx') {
        const { workbook } = await read(0);
        if (!workbook) throw new Error('未生成完整工作簿');
        blob = new Blob([Uint8Array.from(atob(workbook), ch => ch.charCodeAt(0))],
          { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' });
      } else {
        const grid = matrix(data, await complete(data, read));
        if (mode === 'print') { printReport(data, grid); return; }
        blob = new Blob([csv(grid)], { type: 'text/csv;charset=utf-8' });
      }
      const link = document.createElement('a');
      link.href = URL.createObjectURL(blob);
      link.download = info.title + '.' + mode;
      link.click();
      URL.revokeObjectURL(link.href);
    } catch (e) { warn(describeError(e)); } finally { setBusy(false); }
  };
  const move = (start: number, next?: RecordRow) => {
    setVersion(fixed); setDrill(next); setOffset(start); warn('');
  };
  return <Space direction="vertical" size="middle" style={{ width: '100%' }}>
    <Typography.Text strong>{info.title} · {info.source} · 按{info.date}时间 · 截至 {new Date(data.until).toLocaleString()} 前</Typography.Text>
    <Typography.Text type="secondary">{info.formula} 按当前实绩统计，日历区间使用 UTC。</Typography.Text>
    <Space wrap>
      {drill && <Button disabled={busy} onClick={() => move(0)}>返回分组</Button>}
      <Link to={info.path}>前往业务办理</Link>
      <Button disabled={busy || !data.total} onClick={() => void exportAll('csv')}>导出完整 CSV</Button>
      <Button disabled={busy || !data.total || data.total > 10000} onClick={() => void exportAll('xlsx')}>导出 Excel</Button>
      <Button disabled={busy || !data.total} onClick={() => void exportAll('print')}>打印全部</Button>
      <Typography.Text>{busy ? '正在核对所有记录…' : '共 ' + data.total + ' 行'}</Typography.Text>
      {data.total > 10000 && <Typography.Text>超过工作簿上限，请用完整 CSV。</Typography.Text>}
    </Space>
    {failure && <Alert message={failure} type="error" />}
    <Table size="small" scroll={{ x: 'max-content' }} dataSource={data.rows.map((r, index) => ({ key: String(index), ...r }))}
      pagination={{ current: offset / 25 + 1, total: data.total, pageSize: 25, showSizeChanger: false, disabled: busy,
        onChange: page => move((page - 1) * 25, drill) }}
      columns={[...Object.entries(columns).map(([key, title]) => ({ title, dataIndex: key,
        render: (value: string | null) => display(key, value, data.view) })),
      { title: '核对', render: (_: unknown, r: RecordRow) => dimensions.length
        ? <Button size="small" disabled={busy} onClick={() => move(0,
          Object.fromEntries(dimensions.map(k => [k, r[k] ?? null])))}>查看明细</Button>
        : data.view.startsWith('exchange_') && r.reference && r.category
          ? <Link to={info.path + '&' + new URLSearchParams({ peer: r.category, message: r.reference,
            owner: String(filter.owner_id) })}>核对消息</Link>
        : r.reference && filter.topic === 'tasks'
          ? <Link to={'/tasks?search=' + encodeURIComponent(r.reference)}>查看任务</Link> : <Link to={info.path}>业务办理</Link> }]} />
  </Space>;
}
