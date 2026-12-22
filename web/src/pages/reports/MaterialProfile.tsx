import { Alert, Button, Descriptions, Drawer, Input, Space, Table, Typography } from 'antd';
import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { useSession } from '../../app/session-context';
import { invokeRead } from '../../api/commands';
import { describeError } from '../../api/errors';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { csv, display } from './metricBooks';
import { kinds } from './supplyFacts';
import type { View } from './historyFacts';

const measures = {
  physical: '仓内实物', transit: '在途', reserved: '预占', frozen: '数量冻结', inspection: '待检',
  available: '当前可分配', sales: '销售未占', production: '生产未占', remaining: '扣需求后余量',
  prior_gap: '当前缺口', delayed: '逾期未到', consumed: '近 30 天实耗', coverage_days: '预计保障天数',
  lead_days: '平均到货天数', deviation_hours: '平均偏差（小时）',
};
const fields = { kind: '来源', number: '业务编号', line: '行号', notice: '到货通知', state: '状态',
  at: '需用、供应或建任务时间', qty: '未占需求或未到量', held: '需求已占', planned: '任务计划', confirmed: '确认', posted: '过账' };
const jumps: [View, string][] = [['health', '库存明细'], ['sku', '收发存'], ['position', '按库位核查'],
  ['flow', '查看流水'], ['consume', '消耗趋势']];
type Source = Record<string, string | null> & { kind: string; number: string };
type Profile = { snapshot: string; total: number; as_of: string; rows: Source[];
  summary: Record<string, string | null> };
type Props = { filter: { warehouse_id: number; owner_id: number; product_id: number }; jump: (v: View) => void };
const cap = 'CAP-RPT-022';
const size = 25;
const destinations: Record<string, string> = {
  sales: '/outbound', production: '/production', task: '/tasks', transfer_in: '/operations', transfer_out: '/operations',
  scheduled: '/inbound', expected: '/inbound', delayed: '/inbound', unknown: '/inbound',
};

function cell(source: Source, key: string) {
  if (key === 'kind') return source.kind === 'task' ? '任务 · ' + display('category', source.task_kind) :
    kinds.get(source.kind) ?? '待核实';
  return source[key] == null ? '—' : display(key, String(source[key]));
}

export function MaterialProfile({ filter, jump }: Props) {
  const [open, show] = useState(false);
  return <>
    <Button onClick={() => show(true)}>物料档案</Button>
    <Drawer width={1040} open={open} title="物料综合档案" onClose={() => show(false)}>
      {open && <Dossier filter={filter} jump={v => { show(false); jump(v); }} />}
    </Drawer>
  </>;
}

function Dossier({ filter, jump }: Props) {
  const { token } = useSession();
  const [query, set] = useState<{ search: string; offset: number; snapshot?: string }>({ search: '', offset: 0 });
  const { data, loading, error, reload } = useCapabilityRead<Profile>(cap, { ...filter, ...query, limit: size });
  const [busy, working] = useState(false);
  const [failed, fail] = useState('');
  const live = useRef(false);
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);
  const summary = data?.summary;
  const download = async () => {
    if (!data || !summary) return;
    const rows: Source[] = [];
    working(true);
    fail('');
    try {
      do {
        const { result } = await invokeRead<Profile>(token, cap, { ...filter, search: query.search,
          offset: rows.length, limit: 200, snapshot: data.snapshot });
        if (!live.current) return;
        if (result.total !== data.total || result.snapshot !== data.snapshot || (!result.rows.length && data.total) ||
            result.rows.length + rows.length > data.total) throw new Error('范围已变化，请重新查询。');
        rows.push(...result.rows);
      } while (rows.length < data.total);
      const content = csv([['物料', '单位', '档案时间', '来源检索', ...Object.values(measures)],
        [summary.sku!, summary.uom!, data.as_of, query.search, ...Object.keys(measures).map(k => summary[k] ?? '数据不足')],
        [], Object.values(fields), ...rows.map(row => Object.keys(fields).map(k => cell(row, k)))]);
      const link = document.createElement('a');
      link.href = URL.createObjectURL(new Blob([content], { type: 'text/csv;charset=utf-8' }));
      link.download = '物料档案-' + summary.sku + '.csv';
      link.click();
      URL.revokeObjectURL(link.href);
    } catch (e) { fail(describeError(e)); } finally { working(false); }
  };
  return <Space direction="vertical" size="middle" style={{ width: '100%' }}>
    <Space wrap>{jumps.map(([v, name]) => <Button key={v} onClick={() => jump(v)}>{name}</Button>)}</Space>
    {summary && data && !loading && <>
      <Descriptions size="small" bordered title={summary.sku + ' · ' + summary.name + '（' + summary.uom + '）'}
        extra={display('at', data.as_of)} items={Object.entries(measures).map(([key, label]) =>
          ({ key, label, children: summary[key] ?? '数据不足' }))} />
      <Typography.Text type="secondary">分类 {summary.category ?? '未分类'}。可分配已排除占用等限制。缺口不抵未来供应。
        保障按余量和近 30 天日均实耗估算。供货取近 90 天实到，正偏差表示晚到。任务与需求可能重合。</Typography.Text>
    </>}
    <Space wrap>
      <Input.Search placeholder="按业务编号或到货通知筛选来源" style={{ width: 300 }} maxLength={160}
        disabled={busy} allowClear onSearch={value => { fail(''); set({ search: value.trim(), offset: 0 }); }} />
      <Button disabled={busy} onClick={() => { fail(''); if (!query.offset) void reload();
        else set({ search: query.search, offset: 0 }); }}>刷新档案</Button>
      <Button disabled={loading || !data} loading={busy} onClick={() => void download()}>导出档案及全部匹配来源</Button>
    </Space>
    {(failed || error) && <Alert type="error" message={failed || error} showIcon />}
    <Table<Source> size="small" scroll={{ x: 'max-content' }} loading={loading}
      dataSource={(loading ? [] : data?.rows ?? []).map((r, key) => ({ ...r, key: String(key) }))}
      columns={Object.entries(fields).map(([key, title]) => ({ key, title, render: (_, row) =>
        key === 'number' && destinations[row.kind] ? <Link to={destinations[row.kind] + '?search=' + encodeURIComponent(row.number)}>{row.number}</Link>
          : cell(row, key) }))}
      locale={{ emptyText: error ? '查询未完成' : '没有匹配的未结来源' }}
      pagination={{ current: query.offset / size + 1, total: data?.total, pageSize: size, disabled: busy || loading,
        showSizeChanger: false, onChange: index => set({ ...query, offset: (index - 1) * size, snapshot: data?.snapshot }) }} />
  </Space>;
}
