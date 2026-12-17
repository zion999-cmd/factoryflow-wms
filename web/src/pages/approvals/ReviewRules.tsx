import { Alert, Button, Card, InputNumber, Pagination, Select, Space, Typography } from 'antd';
import { useState } from 'react';
import { useSession } from '../../app/session-context';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { OperationForm } from '../../components/console/OperationForm';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';

type Target = { warehouse_id: number; owner_id: number; kind: string };
type Rule = { version: number; role_ids: number[]; role_names: string[]; total: number;
  roles: { id: number; name: string }[]; conditions: { min_lines: number; min_qty?: string; uom?: string } };
type Impact = { documents: number; requiring_review: number; invalidations: number;
  version: number; digest: string; role_names: string[] };

export function ReviewRules() {
  const { scope, warehouses } = useSession();
  const [owner, setOwner] = useState<number | null>(null);
  const [kind, setKind] = useState('inbound');
  const warehouse = warehouses.find(w => w.id === scope.warehouseId);
  if (!warehouse) return <Alert type="info" message="请先在顶部选择仓库。" />;
  return <Space direction="vertical" size="middle" style={{ width: '100%' }}>
    <Space wrap>
      <Typography.Text strong>{warehouse.code} · {warehouse.name}</Typography.Text>
      <ObjectPicker kind="owner" value={owner} onChange={setOwner} placeholder="选择规则货主" />
      <Select value={kind} style={{ width: 164 }} onChange={setKind}
        options={[{ value: 'inbound', label: '入库单下发' }, { value: 'outbound', label: '出库单首次分配' },
          { value: 'production', label: '生产工单下达' }]} />
    </Space>
    {owner && <RuleEditor key={kind + owner} target={{ warehouse_id: warehouse.id, owner_id: owner, kind }} />}
  </Space>;
}

function RuleEditor({ target }: { target: Target }) {
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [roles, setRoles] = useState<Rule['roles']>([]);
  const [minLines, setMinLines] = useState(1);
  const [qty, setQty] = useState<string | null>(null);
  const [unit, setUnit] = useState<{ id: number; code: string } | null>(null);
  const [proposal, setProposal] = useState<Record<string, unknown>>();
  const query = useCapabilityRead<Rule>('CAP-DOC-005', {
    ...target, action: 'read', search, limit: 20, offset: (page - 1) * 20,
  });
  const current = query.data;
  const clear = () => setProposal(undefined);
  const preview = () => setProposal({ ...target, role_ids: roles.map(r => r.id),
    min_lines: roles.length ? minLines : 1, ...(roles.length && qty && unit ? { min_qty: qty, uom: unit.code } : {}) });
  return <Space direction="vertical" size="middle" style={{ width: '100%' }}>
    {query.error && <Alert type="error" message={query.error} />}
    {current && <Card size="small" title={'现行规则 · 第 ' + current.version + ' 版'}>
      {current.role_names.length ? '至少 ' + current.conditions.min_lines + ' 行' +
        (current.conditions.uom ? ' 且合计至少 ' + current.conditions.min_qty + ' ' + current.conditions.uom : '') +
        '，由 ' + current.role_names.join(' → ') + ' 审批' : '无需业务审批，可直接下达'}
    </Card>}
    <Typography.Text strong>新规则</Typography.Text>
    <Typography.Text>按签核顺序添加岗位，最多五级。每一级须由不同人员处理。清空岗位可恢复直接下达。</Typography.Text>
    <Space wrap>
      <Select showSearch filterOption={false} value={null} placeholder="搜索并添加审批岗位" style={{ width: 245 }}
        disabled={roles.length >= 5} loading={query.loading}
        options={query.loading ? [] : current?.roles.map(r => ({ label: r.name, value: r.id }))}
        onSearch={value => { setSearch(value); setPage(1); }}
        onChange={value => {
          const role = current?.roles.find(r => r.id === value);
          if (role) { clear(); setRoles([...roles, role]); setSearch(''); setPage(1); }
        }} />
      <Pagination size="small" hideOnSinglePage total={current?.total} current={page}
        pageSize={20} showSizeChanger={false} onChange={setPage} />
    </Space>
    {roles.map((r, i) => <div key={i}>第 {i + 1} 级 {r.name}
      <Button type="link" onClick={() => { clear(); setRoles(roles.filter((_, j) => i !== j)); }}>移除</Button></div>)}
    {roles.length ? <Space wrap>
      最少行数<InputNumber min={1} precision={0} value={minLines}
        onChange={v => { clear(); setMinLines(v || 1); }} />
      数量下限<InputNumber stringMode min="0.0001" precision={4} placeholder="选填" value={qty}
        onChange={v => { clear(); setQty(v); }} />
      <ObjectPicker kind="uom" value={unit?.id} onChange={(_, row) => { clear(); setUnit(row); }} placeholder="数量单位" />
    </Space> : <Alert type="warning" message="未指定岗位，将允许直接下达。" />}
    <Button onClick={preview} disabled={!current || query.loading || (!!roles.length && !!qty !== !!unit)}>
      预览规则影响
    </Button>
    {proposal && <Preview key={JSON.stringify(proposal)} proposal={proposal} onDone={() => {
      clear(); setRoles([]); setQty(null); setUnit(null); setMinLines(1); void query.reload();
    }} />}
  </Space>;
}

function Preview({ proposal, onDone }: { proposal: Record<string, unknown>; onDone: () => void }) {
  const { data, error, reload, loading } = useCapabilityRead<Impact>('CAP-DOC-005', { ...proposal, action: 'preview' });
  return <Space direction="vertical">
    {error && <Alert type="error" message={error} />}
    {data && !loading && <>
      <Alert type={data.invalidations ? 'warning' : 'info'} showIcon
        message={data.role_names.join(' → ') || '直接下达'}
        description={'待下达 ' + data.documents + ' 单，其中 ' + data.requiring_review +
          ' 单需审批。将使 ' + data.invalidations + ' 份在审或已批申请失效。'} />
      <OperationForm title="应用审批规则" buttonLabel="应用审批规则" capabilityId="CAP-DOC-006"
        description="应用后，失效的申请不能再执行。仍需审批的单据必须重新送审。"
        base={{ ...proposal, version: data.version, digest: data.digest }}
        fields={[{ name: 'reason', label: '变更原因', rules: [{ required: true, message: '请填写原因' }] }]}
        onDone={onDone} />
    </>}
    <Button type="link" loading={loading} onClick={reload}>重新核实影响</Button>
  </Space>;
}
