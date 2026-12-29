import { useSearchParams } from 'react-router-dom';
import { Statements } from './statements/Statements';
import { Designer } from './designer/Designer';
/**
 * Reports and traceability (P0006.3 §13).
 *
 * Every report is a query over authoritative facts, filtered **before** paging and aggregation, so
 * a total can never include a row the caller may not see. The screen does not aggregate by itself:
 * it renders what the server returned and labels the unit of measure of every number.
 *
 * Export writes the *currently filtered* rows the operator can already read - nothing is exported
 * from a wider set than the one on screen.
 */
import { Alert, Button, Card, DatePicker, Input, Select, Space, Table, Tabs, Typography } from 'antd';
import { useEffect, useRef, useState } from 'react';
import { EventCenter } from './EventCenter';
import { Capacity } from './Capacity';
import { books } from './metricBooks';
import { Metrics } from './Metrics';
import { Supply } from './Supply';
import { csvCell, movement } from './historyFacts';
import { reportKey, reportRange } from './reportRange';
import { History } from './History';
import { Page } from '../../components/Page';
import { usePageBusinessContext } from '../../copilot/page-context';
import { StatusTag } from '../../components/StatusTag';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { useConsoleQuery } from '../../components/console/useConsoleQuery';
import { useSession } from '../../app/session-context';
import { loadReport, type ReportKind } from '../../api/console';

const TABS: { key: ReportKind; label: string; description: string }[] = [
  { key: 'balance', label: '库存余额', description: '按库位与库存身份的在手/预占/冻结/可分配。' },
  { key: 'ledger', label: '库存流水', description: '每一次库存变动及其对应的过账记录。' },
  { key: 'documents', label: '业务单据', description: '入库与出库单据的进度与状态。' },
  { key: 'tasks', label: '任务与异常', description: '任务状态、确认与过账进度。' },
  { key: 'commands', label: '过账记录', description: '每一次库存过账及其补偿关系。' },
  { key: 'approvals', label: '审批记录', description: '审批请求、决定与核销时间。' },
  { key: 'quality', label: '质量转换', description: '质量状态转换的守恒记录。' },
];

export function ReportsPage() {
  const { scopeGeneration, canAll, can } = useSession();
  const [params,setParams]=useSearchParams();
  const view=params.get('view');
  const statements=canAll(['report.statement','masterdata.read','stock.read','return.read'])&&(can('inbound.read')||can('outbound.read'));
  const metrics=books.some(b=>canAll(b.permissions));
  const supply=canAll(['stock.read','inbound.read','production.read','outbound.read','task.read']);
  const allowed=TABS.filter(tab=>can('stock.read')&&(tab.key==='documents'?canAll(['inbound.read','outbound.read']):tab.key!=='tasks'||can('task.read')));
  const valid=[...(can('stock.read')?['designer','events','history']:[]), ...(statements?['statements']:[]),
    ...(metrics?['metrics']:[]), ...(supply?['supply']:[]), ...(can('designer.read')?['capacity']:[]), ...allowed.map(t=>t.key)];
  const kind=view&&valid.includes(view)?view:can('stock.read')?'balance':metrics?'metrics':statements?'statements':'capacity';
  function setKind(tab:string){
    const next=new URLSearchParams(params);
    next.set('view',tab);
    setParams(next);
  }
  usePageBusinessContext({ module: 'reports' });
  return (
    <Page
      title="报表与追溯"
      breadcrumb={['分析与智能', '报表']}
      description="所有报表在分页与聚合之前已按权限过滤；数量按计量单位分别显示，不跨单位相加。"
    >
      <Tabs
        activeKey={kind}
        onChange={setKind}
        items={[...(can('stock.read') ? [{ key: 'designer', label: '报表设计', children: kind==='designer'?<Designer key={scopeGeneration} visit={setKind} />:null }, { key: 'events', label: '业务事件', children: kind==='events'?<EventCenter key={scopeGeneration} />:null }] : []),
          ...(statements
            ? [{key:'statements',label:'企业对账',children:kind==='statements'?<Statements key={scopeGeneration}/>:null}]:[]),
          ...(metrics
          ? [{ key: 'metrics', label: '标准经营指标', children: <Metrics key={scopeGeneration} /> }] : []),
          ...(can('stock.read') ? [{ key: 'history', label: '收发存与消耗', children: <History key={scopeGeneration} /> }] : []),
          ...(supply
            ? [{ key: 'supply', label: '分时供需测算', children: <Supply key={scopeGeneration} /> }] : []),
          ...(can('designer.read') ? [{ key: 'capacity', label: '库容与空间', children: <Capacity key={scopeGeneration} /> }] : []),
          ...allowed.map((tab) => ({
          key: tab.key,
          label: tab.label,
          children: <ReportView key={scopeGeneration} kind={tab.key} description={tab.description} />,
        }))]}
      />
    </Page>
  );
}

function ReportView({ kind, description }: { kind: ReportKind; description: string }) {
  const { scope, token } = useSession();
  const [exporting, setExporting] = useState(false);
  const [warning, warn] = useState('');
  const generation = useRef(0);
  useEffect(() => () => { generation.current += 1; }, []);
  const [search, setSearch] = useState('');

  const query = useConsoleQuery(
    (token, filters) => loadReport(token, kind, filters),
    { pageSize: 50, initial: { owner_id: scope.ownerId ?? undefined } },
  );
  const data = query.rows as {
    rows?: Record<string, unknown>[];
    total?: number;
    range_on_hand_by_uom?: { uom: string; qty: string }[] | null;
  };
  const rows = data.rows ?? [];

  const filter = (next: Record<string, unknown>) => {
    generation.current += 1;
    warn('');
    query.apply({ ...query.applied, ...next });
  };
  const filters = (
    <Space wrap>
      {['balance', 'ledger', 'quality'].includes(kind) && <>
        <ObjectPicker kind="product" placeholder="物料" ownerId={scope.ownerId}
          onChange={value => filter({ product_id: value ?? undefined })} />
        <ObjectPicker kind="location" placeholder="库位" warehouseId={scope.warehouseId}
          onChange={value => filter({ location_id: value ?? undefined })} />
      </>}
      {kind === 'ledger' && <Select allowClear placeholder="变动类型" style={{ width: 180 }}
        options={Object.entries(movement).map(([value, label]) => ({ value, label }))}
        onChange={value => filter({ movement_type: value })} />}
      {['ledger', 'quality'].includes(kind) && <DatePicker.RangePicker size="small" showTime
        onChange={range => filter({ date_from: range?.[0]?.toISOString(), date_to: range?.[1]?.toISOString() })} />}
      {(kind === 'documents' || kind === 'tasks') && (
        <Input.Search size="small" allowClear placeholder="单号/任务号" style={{ width: 200 }}
          value={search} onChange={(event) => setSearch(event.target.value)}
          onSearch={(value) => filter({ search: value || undefined })} />
      )}
      <Button size="small" onClick={() => void query.reload()}>刷新</Button>
      <Button size="small" loading={exporting} disabled={query.loading || !!query.error || !query.total}
        onClick={() => void exportAll()}>导出全部筛选结果</Button>
    </Space>
  );

  /**
   * Export the **whole filtered range**, not the page on screen: the export reads the same
   * authorised query in bounded batches, so it can never contain a row the caller may not see.
   */
  const exportAll = async () => {
    setExporting(true);
    const started = generation.current;
    warn('');
    try {
      const collected = await reportRange(kind, query.total, (offset, limit) => {
        if (started !== generation.current) throw new Error('筛选已变化');
        return loadReport(token, kind, { ...query.applied, warehouse_id: scope.warehouseId ?? undefined, offset, limit });
      });
      if (started === generation.current) exportRows(kind, collected);
    } catch {
      if (started === generation.current) warn('读取失败或范围变化，未导出文件。请刷新后重试。');
    } finally {
      setExporting(false);
    }
  };

  return (
    <Card size="small" title={`${description}（${query.total} 行）`}>
      {filters}
      {warning && <Alert type="error" message={warning} />}
      {query.error && <Alert type="error" showIcon message={query.error} style={{ marginTop: 8 }} />}
      <Table
        size="small"
        rowKey={row => reportKey(kind, row)}
        loading={query.loading}
        dataSource={rows}
        style={{ marginTop: 8 }}
        pagination={{
          current: query.page + 1,
          pageSize: query.pageSize,
          total: query.total,
          showTotal: (count) => `共 ${count} 条（已按筛选条件统计）`,
          onChange: (page) => query.setPage(page - 1),
        }}
        columns={columnsFor(kind)}
      />
      {data.range_on_hand_by_uom && (
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          本范围在手合计：{data.range_on_hand_by_uom
            .map((item) => `${item.qty} ${item.uom}`).join(' · ')}
        </Typography.Text>
      )}
    </Card>
  );
}

function columnsFor(kind: ReportKind) {
  switch (kind) {
    case 'balance':
      return [
        { title: '物料', width: 160, render: (_: unknown, row: Record<string, unknown>) =>
          String(row.sku ?? row.product_id ?? '—') },
        { title: '货主', dataIndex: 'owner_code', width: 100 },
        { title: '库位', dataIndex: 'location_code', width: 150 },
        { title: '质量', dataIndex: 'quality_status', width: 110 },
        { title: '批次', dataIndex: 'lot_code', width: 110 },
        { title: '在手', dataIndex: 'on_hand', width: 100 },
        { title: '预占', dataIndex: 'reserved', width: 100 },
        { title: '冻结', dataIndex: 'held', width: 100 },
        { title: '可分配', dataIndex: 'allocatable', width: 100 },
        { title: '单位', dataIndex: 'uom', width: 70 },
      ];
    case 'ledger':
      return [
        { title: '时间', dataIndex: 'at', width: 170,
          render: (value: string) => value?.replace('T', ' ').slice(0, 19) ?? '—' },
        { title: '变动', dataIndex: 'qty_change', width: 100 },
        { title: '单位', dataIndex: 'uom', width: 70 },
        { title: '类型', dataIndex: 'movement_type', width: 140, render: (v: string) =>
          v === 'receipt' || v === 'putaway' ? movement[v] + ' (' + v + ')' : movement[v] ?? '其他过账' },
        { title: '物料', dataIndex: 'sku', width: 130 },
        { title: '库位', dataIndex: 'location_code', width: 110 },
        { title: '货主', dataIndex: 'owner_code', width: 110 },
        { title: '任务', dataIndex: 'task_ref', width: 140,
          render: (value: string | null) => value ?? '—' },
        { title: '过账编号', dataIndex: 'command_id', width: 90,
          render: (value: number | null) => value ?? '—' },
        { title: '操作者', dataIndex: 'actor', width: 110 },
      ];
    case 'documents':
      return [
        { title: '类别', dataIndex: 'kind', width: 100, render: (v: string) =>
          v === 'inbound_order' ? '入库单' : v === 'receipt' ? '收货单' : '出库单' },
        { title: '单号', dataIndex: 'order_no', width: 180 },
        { title: '状态', dataIndex: 'state', width: 120,
          render: (value: string) => <StatusTag state={value} /> },
        { title: '货主', dataIndex: 'owner_code', width: 100 },
        { title: '创建', dataIndex: 'created_at', width: 170,
          render: (value: string | null) => value?.replace('T', ' ').slice(0, 19) ?? '—' },
      ];
    case 'tasks':
      return [
        { title: '任务号', dataIndex: 'task_no', width: 180 },
        { title: '类型', dataIndex: 'kind', width: 100 },
        { title: '状态', dataIndex: 'state', width: 110,
          render: (value: string) => <StatusTag state={value} /> },
        { title: '执行人', dataIndex: 'assigned_to', width: 120,
          render: (value: string | null) => value ?? '未分派' },
        { title: '已确认/已过账', width: 150,
          render: (_: unknown, row: Record<string, unknown>) =>
            `${row.confirmed_lines ?? 0} / ${row.posted_lines ?? 0}` },
        { title: '创建', dataIndex: 'created_at', width: 170,
          render: (value: string | null) => value?.replace('T', ' ').slice(0, 19) ?? '—' },
      ];
    case 'commands':
      return [
        { title: '过账编号', dataIndex: 'id', width: 90 },
        { title: '引用', dataIndex: 'command_ref', width: 260 },
        { title: '补偿过账', dataIndex: 'compensates_command_id', width: 120,
          render: (value: number | null) => value ?? '—' },
        { title: '审批引用', dataIndex: 'approval_ref', width: 160,
          render: (value: string | null) => value ?? '—' },
        { title: '时间', dataIndex: 'created_at', width: 170,
          render: (value: string | null) => value?.replace('T', ' ').slice(0, 19) ?? '—' },
      ];
    case 'approvals':
      return [
        { title: '审批', dataIndex: 'approval_id', width: 220 },
        { title: '状态', dataIndex: 'status', width: 110,
          render: (value: string) => <StatusTag state={value} /> },
        { title: '申请人', dataIndex: 'requested_by', width: 120 },
        { title: '批准人', dataIndex: 'decided_by', width: 120,
          render: (value: string | null) => value ?? '—' },
        { title: '核销时间', dataIndex: 'consumed_at', width: 170,
          render: (value: string | null) => value?.replace('T', ' ').slice(0, 19) ?? '—' },
      ];
    default:
      return [
        { title: '时间', dataIndex: 'created_at', width: 170,
          render: (value: string | null) => value?.replace('T', ' ').slice(0, 19) ?? '—' },
        { title: '物料', dataIndex: 'sku', width: 120 },
        { title: '库位', dataIndex: 'location_code', width: 120 },
        { title: '从', dataIndex: 'from_status', width: 120 },
        { title: '到', dataIndex: 'to_status', width: 120 },
        { title: '数量', dataIndex: 'qty', width: 100 },
        { title: '单位', dataIndex: 'uom', width: 70 },
        { title: '审批', dataIndex: 'approval_id', width: 100,
          render: (value: number | null) => value ?? '—' },
        { title: '操作者', dataIndex: 'actor', width: 110 },
      ];
  }
}

/** Export exactly the rows on screen: no wider set than the caller could already read. */
function exportRows(kind: ReportKind, rows: Record<string, unknown>[]): void {
  if (rows.length === 0) return;
  const header = Array.from(new Set(rows.flatMap(row => Object.keys(row))))
    .filter(key => !rows.some(row => row[key] !== null && typeof row[key] === 'object'));
  const csv = [header.join(','), ...rows.map(row => header
    .map(key => csvCell(String(row[key] ?? ''))).join(','))].join('\r\n');
  const blob = new Blob([`\uFEFF${csv}`], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = `${kind}-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, '')}.csv`;
  link.click();
  URL.revokeObjectURL(url);
}
