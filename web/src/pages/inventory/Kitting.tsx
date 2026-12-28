import { Alert, Button, Card, Input, Pagination, Space, Table, Tag, message } from 'antd';
import { useEffect, useState } from 'react';
import { listApprovals, requestApproval } from '../../api/client';
import type { ApprovalSummary } from '../../api/types';
import type { PickerRow, StockPage, StockRow } from '../../api/console';
import { describeError } from '../../api/errors';
import { useSession } from '../../app/session-context';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { OperationForm } from '../../components/console/OperationForm';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';

type Line = { sku: string; uom: string; lot: string; qty: string; location: string;
  location_id: number; version: number };
type Part = Line & { identity_id: number; loss: string };
type Site = { warehouse_id: number; owner_id: number };
type Plan = Site & { action: 'assemble'|'disassemble'|'reverse'; basis: string;
  kit: Line & { product_id: number; source?: number }; components: Part[] };
type RecordRow = { plan: Plan; current?: Plan; posting_id: number; operator: string; reviewer: string; observed: string;
  returned: boolean; at: string; entries: Line[] };
const names = { assemble: '组套', disassemble: '拆套', reverse: '完整撤销' };
const key = 'CAP-KIT-002';
function label(r: Line) {
  return r.sku + ' · ' + (r.lot || '无批号') + ' · ' + r.location + ' · ' + r.qty + ' ' + r.uom;
}

export function KitFacts({ facts }: { facts: unknown }) {
  const p = facts as Plan;
  return <div>
    <strong>{names[p.action]} · {label(p.kit)}</strong>
    {p.components.map(r => <div key={r.identity_id + '/' + r.location_id}>
      组件 {label(r)}{Number(r.loss) > 0 && <Tag color="red">未回收 {r.loss} {r.uom}</Tag>}
    </div>)}
    <div>依据 · {p.basis}</div>
  </div>;
}

export function Kitting() {
  const { scope, scopeGeneration } = useSession();
  return scope.warehouseId && scope.ownerId ?
    <Batch key={scopeGeneration} site={{ warehouse_id: scope.warehouseId, owner_id: scope.ownerId }} /> :
    <Alert message="请先选择作业仓库和货主。" />;
}

function Batch({ site }: { site: Site }) {
  const { can, token, session } = useSession();
  const allowed = can('kit.execute') && can('approval.read') && can('masterdata.read');
  const [parts, setParts] = useState<Part[]>([]);
  const [sku, setSku] = useState<PickerRow | null>(null);
  const [filter, setFilter] = useState<number | null>(null);
  const [loc, setLoc] = useState<PickerRow | null>(null);
  const [lot, setLot] = useState('');
  const [qty, setQty] = useState('');
  const [basis, setBasis] = useState('');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [stockPage, setStockPage] = useState(1);
  const [approvalPage, setApprovalPage] = useState(1);
  const [source, setSource] = useState<RecordRow | null>(null);
  const [action, setAction] = useState<Plan['action']>('assemble');
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  const [error, setError] = useState('');
  const [requests, setRequests] = useState<{ approvals: ApprovalSummary[]; total: number }>();
  const stock = useCapabilityRead<StockPage>('CAP-WEB-003', allowed && !source ?
    { ...site, ...(filter ? { product_id: filter } : {}), limit: 6, offset: (stockPage - 1) * 6 } : null);
  const history = useCapabilityRead<{ rows: RecordRow[]; total: number }>('CAP-KIT-001',
    { ...site, ...(search ? { lot: search } : {}), limit: 5, offset: (page - 1) * 5 });
  useEffect(() => {
    if (!allowed) return;
    let current = true;
    void listApprovals(token, { view: 'mine', capability_id: key, limit: 5, offset: (approvalPage - 1) * 5 })
      .then(data => { if (current) setRequests(data); })
      .catch(e => { if (current) { setRequests(undefined); setError(describeError(e)); } });
    return () => { current = false; };
  }, [allowed, token, revision, approvalPage]);

  function refresh() {
    setError('');
    setRevision(r => r + 1);
    void history.reload();
    void stock.reload();
  }
  function reset() {
    setParts([]); setSource(null); setAction('assemble'); setBasis(''); setLot(''); setQty('');
  }
  function add(r: StockRow) {
    if (!r.location_code || !r.product_version || !r.sku) return;
    setParts([...parts, { identity_id: r.identity_id, location_id: r.location_id, location: r.location_code,
      qty: '', loss: '0', version: r.product_version, lot: r.lot_code ?? '', sku: r.sku, uom: r.uom }]);
  }
  function prepare(row: RecordRow, kind: 'disassemble'|'reverse') {
    if (!row.current) return;
    setSource({ ...row, plan: row.current }); setAction(kind); setParts(row.current.components); setBasis('');
    message.info('已载入原组合，请在上方核实明细和依据。');
  }
  async function apply() {
    const kit = source ? { ...source.plan.kit, source: source.posting_id } :
      (sku?.uom && sku.product_version && loc ? { product_id: sku.id, sku: sku.code, version: sku.product_version,
        location_id: loc.id, location: loc.code, uom: sku.uom, lot, qty } : null);
    if (!basis.trim() || !kit?.lot || !kit.qty || parts.length < 2 || parts.some(r => !r.qty || !r.loss)) {
      setError('请核对套件物料、库位、新批号、数量、至少两种组件和作业依据。');
      return;
    }
    setBusy(true);
    try {
      await requestApproval(token, key, { ...site, action, kit, components: parts, basis });
      reset(); setApprovalPage(1); refresh(); message.success('申请已登记，等待独立审批。');
    } catch (e) { setError(describeError(e) + ' 如未收到回执，请刷新并核对本人申请。'); }
    finally { setBusy(false); }
  }

  return <Space direction="vertical" style={{ width: '100%' }}>
    <Button onClick={refresh}>刷新组拆套记录</Button>
    {error && <Alert type="error" message={error} />}
    {allowed && <Card title={names[action] + '申请'}>
      <Space direction="vertical" style={{ width: '100%' }}>
        {!source ? <>
          <Space wrap>
            <ObjectPicker kind="product" placeholder="成套物料" ownerId={site.owner_id} value={sku?.id}
              onChange={(_, r) => setSku(r)} />
            <ObjectPicker kind="location" placeholder="成套库位" warehouseId={site.warehouse_id}
              value={loc?.id} onChange={(_, r) => setLoc(r)} />
            <Input placeholder="新成套批号" value={lot} onChange={e => setLot(e.target.value)} />
            <Input placeholder="成套数量" suffix={sku?.uom} value={qty} onChange={e => setQty(e.target.value)} />
          </Space>
          <ObjectPicker kind="product" placeholder="筛选组件物料" ownerId={site.owner_id} value={filter}
            onChange={v => { setFilter(v); setStockPage(1); }} />
          {stock.error && <Alert type="error" message={stock.error} />}
          <Table<StockRow> size="small" loading={stock.loading} rowKey={r => r.identity_id + '/' + r.location_id}
            dataSource={stock.data?.rows} pagination={{ current: stockPage, pageSize: 6, total: stock.data?.total,
              onChange: setStockPage, showSizeChanger: false }}
            columns={[{ title: '组件', dataIndex: 'sku' }, { title: '库位', dataIndex: 'location_code' },
              { title: '批次', dataIndex: 'lot_code' }, { title: '可分配', render: (_, r) => r.allocatable + ' ' + r.uom },
              { title: '作业', render: (_, r) => <Button disabled={!!r.hu_id || !!r.serial_no ||
                !['pickface', 'bulk', 'shelf'].includes(r.location_kind ?? '') || !Number(r.allocatable) ||
                parts.some(p => p.identity_id === r.identity_id && p.location_id === r.location_id)}
                onClick={() => add(r)}>加入组件</Button> }]} />
        </> : <strong>原成套批 · {label(source.plan.kit)}</strong>}
        {parts.map((r, i) => <Space key={r.identity_id + '/' + r.location_id} wrap>
          <span>{label(r)}</span>
          {action !== 'reverse' && <Input placeholder={source ? '未回收量' : '组件总用量'}
            value={source ? r.loss : r.qty} onChange={e => setParts(parts.map((p, j) => i === j ?
              { ...p, [source ? 'loss' : 'qty']: e.target.value } : p))} />}
          {!source && <Button onClick={() => setParts(parts.filter(p => p !== r))}>移除</Button>}
        </Space>)}
        {action === 'disassemble' && <Alert message="各行填未回收量，全部收回填 0。仅按实收回入库，有缺损须在依据中说明。" />}
        <Input placeholder="组合依据或拆回原因" value={basis} onChange={e => setBasis(e.target.value)} />
        <Space><Button type="primary" loading={busy} onClick={apply}>提交独立审批</Button>
          <Button onClick={reset}>清空草稿</Button></Space>
      </Space>
    </Card>}
    {allowed && <Card title="本人申请 · 先核对实物再执行">
      {requests?.approvals.map(r => r.owner_id === site.owner_id && r.warehouse_id === site.warehouse_id &&
        r.requested_by === session?.principal_id && r.subject && <Card size="small" key={r.approval_id}>
        <KitFacts facts={r.subject} />
        <Tag>{{ approved: '已批准', consumed: '已执行', expired: '已过期', rejected: '已驳回',
          revoked: '已撤销', requested: '待审批' }[r.status] ?? '请核对审批'}</Tag>
        {r.status === 'approved' && <OperationForm capabilityId={key} buttonLabel="确认实作" clearOnClose
          title="组合转换" description={<KitFacts facts={r.subject} />} approvalToken={r.approval_id}
          base={r.subject} fields={[{ name: 'observed', label: '现场核实凭据', rules: [{ required: true }] }]}
          onDone={refresh} />}
      </Card>)}
      {!!requests && requests.total > 5 && <Pagination current={approvalPage} pageSize={5} total={requests.total}
        onChange={setApprovalPage} showSizeChanger={false} />}
    </Card>}
    <Card title="组合批次追溯">
      <Input.Search placeholder="按套件或组件批号查询" allowClear onSearch={v => { setSearch(v.trim()); setPage(1); }} />
      {history.error && <Alert type="error" message={history.error} />}
      {history.data?.rows.map(r => <Card size="small" key={r.posting_id}>
        <KitFacts facts={r.plan} />
        <div>{new Date(r.at).toLocaleString()} · 执行人 {r.operator} · 审批人 {r.reviewer} · {r.observed}</div>
        {r.entries.map((e, i) => <Tag key={i}>{label(e)}</Tag>)}
        {r.returned ? <Tag color="green">已拆回</Tag> : allowed && r.current && r.plan.action === 'assemble' && <Space>
          <Button onClick={() => prepare(r, 'disassemble')}>拆套申请</Button>
          <Button onClick={() => prepare(r, 'reverse')}>原样撤销申请</Button>
        </Space>}
      </Card>)}
      {!!history.data && history.data.total > 5 && <Pagination current={page} pageSize={5}
        total={history.data.total} onChange={setPage} showSizeChanger={false} />}
    </Card>
  </Space>;
}
