import { Alert, Button, Collapse, Drawer, Input, Segmented, Select, Space, Table, Tag, Typography } from 'antd';
import { useState, type ReactNode } from 'react';
import { useSession } from '../../app/session-context';
import { OperationForm } from '../../components/console/OperationForm';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { ReviewRules } from './ReviewRules';
import { canRelease, reviewLabels, type Progress } from './review';

type Kind = 'inbound' | 'outbound' | 'production';
import { PartnerFact } from '../../components/console/PartnerPicker';
type Review = {
  partner?: import('../../api/config').OrderPartner | null;
  id: number; kind: Kind; document_no: string; revision: number; rule_version: number;
  location?: string; required_at?: string; custody?: string; order_version?: number;
  dispatch_mode?: string | null; promised_at?: string | null; priority?: string | null;
  applicant: string; creator: string; digest: string; state: string; step: number;
  role_names: string[]; owner: string; warehouse: string;
  lines: { line_no: number; sku: string; qty: string; uom: string; lot_code?: string; min_remaining_days?: number }[];
  history: { at: string; action: string; actor: string; note: string; step: number }[];
};
type Detail = Progress & {
  revision: number; digest: string; rule_version: number; can_submit: boolean;
  can_withdraw: boolean; role_names: string[]; history: Review[];
};
const kinds = [{ value: 'inbound', label: '入库单' }, { value: 'outbound', label: '出库单' },
  { value: 'production', label: '生产工单' }];
const decisions: Record<string, string> = { submit: '送审', approve: '同意', reject: '驳回',
  withdraw: '撤回', remind: '催办', execute: '执行下达', invalidate: '失效' };

function Trace({ item }: { item: Review }) {
  return <Space direction="vertical">
    <Typography.Text>第 {item.revision} 次申请 · 规则第 {item.rule_version} 版 · 制单人 {item.creator} · 申请人 {item.applicant}</Typography.Text>
    {item.partner && <PartnerFact value={item.partner}/>}
    {item.kind === 'production' && <Typography.Text>
      工单第 {item.order_version} 版 · {item.priority === 'urgent' ? '紧急' : '普通'} · 供料点 {item.location}
      {' · '}{item.custody === 'wms' ? '仓库管理线边库存' : '交接后由制造系统管理'}
      {' · '}{item.required_at && new Date(item.required_at).toLocaleString()}
    </Typography.Text>}
    {item.kind === 'outbound' && <Typography.Text>
      {item.dispatch_mode === 'checked' ? '逐行复核装车' : '直接发运'} · {item.priority === 'urgent' ? '紧急' : '普通'} · 承诺发运 {item.promised_at ? new Date(item.promised_at).toLocaleString() : '未知'}
    </Typography.Text>}
    <Typography.Text>审批顺序 {item.role_names.join(' → ')}</Typography.Text>
    {item.history.map((e, i) => <div key={i}>
      {new Date(e.at).toLocaleString()} {e.actor} <Tag>{decisions[e.action]}</Tag>{e.note}
    </div>)}
  </Space>;
}

export function DocumentReview({ kind, id, eligible, children }: {
  kind: Kind; id: number; eligible: boolean; children: ReactNode;
}) {
  const { can } = useSession();
  const inbound = kind === 'inbound';
  const { data, reload, error, loading } = useCapabilityRead<Detail>(
    inbound ? 'CAP-DOC-007' : kind === 'production' ? 'CAP-DOC-010' : 'CAP-DOC-008', { document_id: id });
  if (error) return <Alert type="error" message={error} action={<Button onClick={reload}>重新读取</Button>} />;
  if (!data) return <Typography.Text type="secondary">正在核实审批进度</Typography.Text>;
  const actions = [...(data.can_submit ? ['submit'] : []), ...(data.can_withdraw ? ['withdraw', 'remind'] : [])];
  return <>
    <Space wrap style={{ marginBlock: 8 }}>
      <Typography.Text strong>业务审批</Typography.Text>
      <Tag color={data.state === 'pending' ? 'gold' : 'default'}>
        {data.required || data.history.length ? reviewLabels[data.state] : '无需审批'}
      </Tag>
      {eligible && !data.required && !!data.history.length && '当前规则可直接下达'}
      {eligible && data.required && data.role_names.join(' → ')}
      {can(kind + '.write') && !loading && actions.map(action =>
        <OperationForm key={action + data.revision} capabilityId={inbound ? 'CAP-DOC-002' : kind === 'production' ? 'CAP-DOC-009' : 'CAP-DOC-003'}
          base={{ action, document_id: id, revision: data.revision, digest: data.digest, rule_version: data.rule_version }}
          buttonProps={{ size: 'small' }} buttonLabel={decisions[action]} title={decisions[action] + '业务单据'}
          fields={[{ name: 'note', label: '说明（选填）', render: () => <Input.TextArea maxLength={500} /> }]}
          onDone={reload} />)}
      <Button type="link" size="small" loading={loading} onClick={reload}>刷新进度</Button>
    </Space>
    {!!data.history.length && <Collapse size="small" items={data.history.map(item => ({
      key: item.id, label: '第 ' + item.revision + ' 次申请 · ' + reviewLabels[item.state],
      children: <Trace item={item} />,
    }))} />}
    {!loading && canRelease(data, eligible) && children}
  </>;
}

function Inbox() {
  const { can } = useSession();
  const general = can('approval.read');
  const visible = kinds.filter(k => general || can(k.value + '.read'));
  const [kind, setKind] = useState<string | undefined>(general ? undefined : visible[0]?.value);
  const [view, setView] = useState(general ? 'pending' : 'mine');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<number>();
  const cap = general ? 'CAP-DOC-001' : (kind === 'inbound' ? 'CAP-DOC-007' : kind === 'production' ? 'CAP-DOC-010' : 'CAP-DOC-008');
  const { data, error, loading, reload } = useCapabilityRead<{ rows: Review[]; total: number }>(
    cap, { view, ...(general && kind ? { kind } : {}), search, limit: 15, offset: (page - 1) * 15 });
  const item = data?.rows.find(r => r.id === selected);
  const clear = () => { setPage(1); setSelected(undefined); };
  return <Space direction="vertical" size="middle" style={{ width: '100%' }}>
    <Space wrap>
      {general && <Segmented value={view} onChange={val => { clear(); setView(val); }}
        options={[{ label: '待我签核', value: 'pending' }, { label: '我已处理', value: 'processed' },
          { label: '我的申请', value: 'mine' }]} />}
      <Select style={{ width: 120 }} value={kind} placeholder="全部单据" options={visible}
        allowClear={general} onChange={val => { clear(); setKind(val); }} />
      <Input.Search maxLength={64} placeholder="按单号搜索" allowClear style={{ width: 210 }}
        onSearch={value => { clear(); setSearch(value.trim()); }} />
      <Button onClick={reload}>刷新待办</Button>
    </Space>
    {error && <Alert type="error" message={error} />}
    <Table<Review> rowKey="id" size="small" dataSource={loading ? [] : data?.rows} loading={loading}
      pagination={{ pageSize: 15, current: page, total: data?.total, showSizeChanger: false, onChange: setPage }}
      columns={[
        { title: '单号', render: (_, row) => <Button type="link" onClick={() => setSelected(row.id)}>{row.document_no}</Button> },
        { title: '类型', render: (_, row) => kinds.find(k => k.value === row.kind)?.label },
        { title: '仓库', dataIndex: 'warehouse' }, { title: '货主', dataIndex: 'owner' },
        { title: '申请人', dataIndex: 'applicant' },
        { title: '审批进度', render: (_, row) => row.state === 'pending' ?
          '第 ' + row.step + ' 级 · ' + row.role_names[row.step - 1] : reviewLabels[row.state] },
      ]} />
    <Drawer open={!!item} onClose={() => setSelected(undefined)} title={item?.document_no} width={640}>
      {item && <Space direction="vertical" size="middle" style={{ width: '100%' }}>
        <Typography.Text strong>{item.warehouse} / {item.owner} {reviewLabels[item.state]}</Typography.Text>
        <Table rowKey="line_no" size="small" dataSource={item.lines} pagination={{ pageSize: 10 }}
          columns={[{ title: '行号', dataIndex: 'line_no' }, { title: '物料', dataIndex: 'sku' },
            { title: '批次', dataIndex: 'lot_code' },
            { title: '最短剩余效期', dataIndex: 'min_remaining_days', render: days => days ? days + ' 天' : '未约定' },
            { title: '数量', dataIndex: 'qty' }, { title: '单位', dataIndex: 'uom' }]} />
        <Trace item={item} />
        {view === 'pending' && can('approval.decide') && <Space>
          {['approve', 'reject'].map(action => <OperationForm key={item.id + action + item.step}
            capabilityId="CAP-DOC-004" buttonLabel={decisions[action]} title={decisions[action] + '业务申请'}
            buttonProps={{ type: 'primary', danger: action === 'reject' }}
            base={{ review_id: item.id, digest: item.digest, step: item.step, action }}
            fields={[{ name: 'note', label: '审批意见', rules: [{ required: true, message: '请填写审批意见' }],
              render: () => <Input.TextArea maxLength={500} /> }]}
            onDone={() => { setSelected(undefined); void reload(); }} />)}
        </Space>}
      </Space>}
    </Drawer>
  </Space>;
}

export function ReviewCenter() {
  const { can, canAny, scopeGeneration } = useSession();
  const [panel, setPanel] = useState<'业务审批' | '审批规则'>();
  return <>
    {canAny(['approval.read', 'inbound.read', 'outbound.read', 'production.read']) &&
      <Button onClick={() => setPanel('业务审批')}>业务审批</Button>}
    {can('config.manage') && <Button onClick={() => setPanel('审批规则')}>审批规则</Button>}
    <Drawer key={scopeGeneration} open={!!panel} title={panel} width={860} destroyOnClose onClose={() => setPanel(undefined)}>
      {panel === '业务审批' && <Inbox />}
      {panel === '审批规则' && <ReviewRules />}
    </Drawer>
  </>;
}
