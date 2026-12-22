import { Alert, Button, Card, Checkbox, Input, Select, Space, Table, Typography } from 'antd';
import { useState } from 'react';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import { describeError } from '../../api/errors';
import { useSubmission } from '../../api/submission';
import { useSession } from '../../app/session-context';
import { Page } from '../../components/Page';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { OwnerChoice, Queue } from './RiskDesk';
import { actions, read, status, topics, type Area, type Case, type Hit, type Inbox, type Key,
  type Rows, type Rule, type Topic } from './riskCatalog';

type Params = Record<string, unknown>;
type Submit = (cap: string, fields: Params) => Promise<void>;
type Preview = { digest: string; matches: number; active: number; proposed: Rule };
type Party = { id: number; code: string; name: string };
type Entry = { action: string; at: string; actor: string; note: string; evidence: { basis?: string; recipient?: string } };

export function AlertsPage() {
  const { scopeGeneration, can, canAll } = useSession();
  const location = useLocation();
  const entries = topics.filter(t => canAll(t.permissions));
  return <Page title="预警中心" description="实时核查不生成待办。执行规则检查后，责任人会在工作台收到站内通知。">
    {entries.length && can('alert.read') ? <Center key={scopeGeneration + location.key} entries={entries} /> :
      <Alert type="warning" message="请核实预警及来源业务读权。" />}
  </Page>;
}

function Center({ entries }: { entries: Topic[] }) {
  const { scope, owners, session } = useSession();
  const [params] = useSearchParams();
  const linked = owners.find(o => o.id === Number(params.get('owner')));
  const [owner, choose] = useState(scope.ownerId ?? linked?.id ?? (session?.global_scope ? Number(params.get('owner')) || null : null));
  const [topic, set] = useState(entries.find(t => t.value === params.get('kind')) ?? entries[0]!);
  const [follow, focus] = useState(!!params.get('case') && owner === Number(params.get('owner')));
  const [product, pick] = useState<number | null>(follow ? Number(params.get('product')) || null : null);
  const [refresh, change] = useState(0);
  const area = owner && scope.warehouseId ? { warehouse_id: scope.warehouseId, owner_id: owner } : null;
  const byProduct = topic.unit === '基本单位';
  const target = follow ? Number(params.get('case')) : undefined;
  const key = area ? { ...area, kind: topic.value, product_id: byProduct ? product ?? undefined : undefined } : null;
  return <Space direction="vertical" style={{ width: '100%' }} size="middle">
    <Card size="small">
      <Space wrap>
        <OwnerChoice owner={owner} change={id => { choose(id); focus(false); pick(null); }} />
        <Select aria-label="风险种类" style={{ width: 198 }} value={topic.value} options={entries}
          onChange={v => { set(entries.find(e => e.value === v)!); focus(false); pick(null); }} />
        {byProduct && <ObjectPicker key={owner} kind="product" ownerId={owner} disabled={!owner} placeholder="选择监测物料"
          currentObject={product ? { id: product, code: '正在核对物料' } : undefined}
          value={product} onChange={v => { pick(v); focus(false); }} />}
        {follow && <Button onClick={() => focus(false)}>查看同类全部</Button>}
        <Button onClick={() => change(n => n + 1)}>刷新</Button>
      </Space>
    </Card>
    {key && (!byProduct || product) ?
      <Monitor key={JSON.stringify([key, target, refresh])} topic={topic} filter={key} target={target}
        updated={() => change(n => n + 1)} /> :
      <Alert message="请选定仓库、货主和规则要求的物料。" />}
    {area && <Card title="跨主题责任待办" size="small">
      <Queue key={owner + '-' + refresh} entries={entries} area={area} />
    </Card>}
  </Space>;
}

function Monitor({ topic, filter, target, updated }: {
  topic: Topic; filter: Key; target?: number; updated: () => void;
}) {
  const { can } = useSession();
  const { write, busy } = useSubmission();
  const [offset, page] = useState(0);
  const [resolved, archive] = useState(false);
  const [selected, select] = useState<Case>();
  const [notice, show] = useState('');
  const size = 10;
  const inbox = useCapabilityRead<Inbox>(read, { ...filter, action: 'inbox', offset, limit: size, resolved, alert_id: target });
  const data = inbox.loading ? null : inbox.data;
  const rule = data?.rule ?? null;
  const [check, setCheck] = useState<string>();
  const [limit, setLimit] = useState<string>();
  const amount = limit ?? rule?.threshold ?? topic.threshold;
  const submit: Submit = async (cap, fields) => {
    if (busy) return;
    show('');
    const result = await write(cap, { ...filter, ...fields });
    if (result.kind === 'done') updated();
    else show(result.kind === 'refused' ? describeError(result.error) : '提交结果尚未确认，请到提交记录核对。');
  };
  const area = { warehouse_id: filter.warehouse_id, owner_id: filter.owner_id };
  return <>
    {inbox.error && <Alert type="error" message={inbox.error} />}
    {notice && <Alert type="warning" message={notice} />}
    {data && <Card size="small" title={topic.label + ' · ' + data.owner_code + (data.sku ? ' · ' + data.sku : '')}
      extra={<Link to={topic.path}>前往原业务</Link>}>
      <Space direction="vertical" style={{ width: '100%' }}>
        <Space wrap>
          {rule ? <Typography.Text strong>规则第 {rule.version} 版 · {rule.enabled ? '启用' : '停用'} ·
            {rule.severity === 'high' ? '高风险' : '普通'} · 通知 {rule.recipient_code}
            {topic.unit !== '固定' && ' · 阈值 ' + rule.threshold + ' ' + topic.unit}</Typography.Text>
            : <Typography.Text>尚未发布规则</Typography.Text>}
          {rule?.enabled && can('alert.scan') && <Button type="primary" disabled={busy}
            onClick={() => void submit('CAP-ALR-003', { action: 'scan', version: rule.version })}>执行规则检查</Button>}
        </Space>
        <Space wrap>
          {topic.unit !== '固定' && <>核查阈值<Input aria-label="核查阈值" style={{ width: 120 }}
            value={amount} onChange={e => { setLimit(e.target.value); setCheck(undefined); }} />{topic.unit}</>}
          <Button disabled={!amount} onClick={() => setCheck(amount)}>实时核查</Button>
          {can('alert.configure') && <Configuration area={area} filter={filter} rule={rule} amount={amount}
            submit={submit} busy={busy} />}
        </Space>
        {check && <Live key={check} filter={filter} threshold={check} />}
        <Checkbox checked={resolved} onChange={e => { archive(e.target.checked); page(0); select(undefined); }}>查看已解除</Checkbox>
        <Table<Case> size="small" scroll={{ x: 'max-content' }} rowKey="id" dataSource={data.rows}
          pagination={{ current: offset / size + 1, pageSize: size, total: data.total, showSizeChanger: false,
            onChange: n => { page((n - 1) * size); select(undefined); } }} columns={[
            { title: '对象', render: (_, r) => r.order_no ?
              <Link to={'/outbound?search=' + encodeURIComponent(r.order_no)}>{r.reference}</Link> : r.reference }, { title: '物料', dataIndex: 'sku' },
            { title: '触发依据', dataIndex: 'basis' },
            { title: '发现时间', render: (_, r) => new Date(r.detected_at).toLocaleString() },
            { title: '责任人', dataIndex: 'assignee' }, { title: '状态', render: (_, r) => status[r.state] },
            { title: '核实', render: (_, r) => <Space><Button onClick={() => select(r)}>处理记录</Button>
              {r.peer && r.message_id && <Link to={topic.path + '&' + new URLSearchParams({
                peer: r.peer, message: r.message_id, owner: String(filter.owner_id) })}>核对消息</Link>}</Space> },
          ]} />
        {selected && <Handling key={selected.id} entry={selected} filter={filter} busy={busy} submit={submit} />}
      </Space>
    </Card>}
  </>;
}

function Live({ filter, threshold }: { filter: Key; threshold: string }) {
  const [offset, page] = useState(0);
  const { data, error, loading, reload } = useCapabilityRead<Rows<Hit> & { as_of: string }>(read,
    { ...filter, action: 'live', threshold, offset, limit: 10 });
  return <Card title="实时风险依据" size="small" extra={<Button onClick={() => void reload()}>重新核查</Button>}>
    {error && <Alert type="error" message={error} />}
    {data && <>本次命中 {data.total} 项，核查时间 {new Date(data.as_of).toLocaleString()}</>}
    <Table<Hit> size="small" loading={loading} rowKey="source" dataSource={data?.rows ?? []}
      pagination={{ total: data?.total, current: offset / 10 + 1, pageSize: 10, showSizeChanger: false,
        onChange: n => page((n - 1) * 10) }} columns={[
        { title: '对象', render: (_, r) => r.order_no ?
              <Link to={'/outbound?search=' + encodeURIComponent(r.order_no)}>{r.reference}</Link> : r.reference }, { title: '物料', dataIndex: 'sku' }, { title: '依据', dataIndex: 'basis' },
        { title: '业务时间', render: (_, r) => r.since ? new Date(r.since).toLocaleString() : '—' },
        { title: '原业务负责人', dataIndex: 'person' },
      ]} />
  </Card>;
}

function Responsible({ area, kind, select }: { area: Area; kind: string; select: (id?: number) => void }) {
  const [search, type] = useState('');
  const [offset, page] = useState(0);
  const { data, loading, error } = useCapabilityRead<Rows<Party>>(read,
    { ...area, kind, action: 'people', search, offset, limit: 20 });
  return <Space>
    <Select aria-label="责任人" placeholder="搜索责任人" showSearch filterOption={false} loading={loading}
      onSearch={s => { type(s); page(0); }} style={{ width: 190 }} onChange={select}
      options={loading ? [] : data?.rows.map(p => ({ value: p.id, label: p.code + ' ' + (p.name || '') }))} />
    {data && data.total > 20 && <>
      <Button disabled={!offset} onClick={() => page(offset - 20)}>上一组</Button>
      <Button disabled={offset + 20 >= data.total} onClick={() => page(offset + 20)}>下一组</Button></>}
    {error && <Alert type="error" message={error} />}
  </Space>;
}

function Configuration({ area, filter, rule, amount, submit, busy }: {
  area: Area; filter: Key; rule: Rule | null; amount: string; submit: Submit; busy: boolean;
}) {
  const [expanded, open] = useState(false);
  const [recipient, select] = useState<number>();
  const [severity, level] = useState(rule?.severity ?? 'normal');
  const [enabled, toggle] = useState(rule?.enabled ?? true);
  const [note, reason] = useState('');
  const [signature, preview] = useState('');
  const proposal = { ...filter, recipient, version: rule?.version ?? 0, threshold: amount, severity, enabled };
  const key = JSON.stringify(proposal);
  return <>
    <Button onClick={() => open(!expanded)}>{expanded ? '收起配置' : '配置规则'}</Button>
    {expanded && <Space direction="vertical">
      <Space wrap>
        <Responsible kind={filter.kind} area={area} select={select} />
        <Select style={{ width: 110 }} options={[{ value: 'normal', label: '普通' }, { value: 'high', label: '高风险' }]}
          value={severity} onChange={level} />
        <Checkbox checked={enabled} onChange={e => toggle(e.target.checked)}>启用</Checkbox>
        <Input placeholder="变更原因" value={note} onChange={e => reason(e.target.value)} maxLength={240} />
        <Button disabled={!recipient || !amount} onClick={() => preview(key)}>预览影响</Button>
      </Space>
      {signature === key && <Impact key={key} submit={submit} busy={busy} proposal={proposal} note={note.trim()} />}
    </Space>}
  </>;
}

function Impact({ proposal, note, submit, busy }: { proposal: Params; note: string; submit: Submit; busy: boolean }) {
  const { data, error, loading, reload } = useCapabilityRead<Preview>(read, { ...proposal, action: 'preview' });
  return <Space wrap>
    {error && <Alert type="error" message={error} />}
    {data && !loading && <>
      <Typography.Text>当前命中 {data.matches} 项，已有 {data.active} 项未解除。拟{data.proposed.enabled ? '启用' : '停用'}，
        阈值 {data.proposed.threshold}，{data.proposed.severity === 'high' ? '高风险' : '普通'}，
        新预警通知 {data.proposed.recipient_code}。发布不转派历史待办。</Typography.Text>
      <Button type="primary" disabled={!note || busy} onClick={() => void submit('CAP-ALR-002',
        { ...proposal, action: 'publish', digest: data.digest, note })}>确认发布</Button>
    </>}
    <Button loading={loading} onClick={() => void reload()}>重新预览</Button>
  </Space>;
}

function Handling({ filter, entry, busy, submit }: { filter: Key; entry: Case; busy: boolean; submit: Submit }) {
  const { can } = useSession();
  const [recipient, select] = useState<number>();
  const [note, set] = useState('');
  const [offset, page] = useState(0);
  const { data, loading, error } = useCapabilityRead<Rows<Entry>>(read,
    { ...filter, action: 'history', alert_id: entry.id, offset, limit: 10 });
  const change = { version: entry.version, alert_id: entry.id, note: note.trim() };
  return <Card size="small" title={entry.reference + ' · ' + status[entry.state]}>
    {error && <Alert type="error" message={error} />}
    <Table<Entry> size="small" rowKey={r => r.action + r.at} loading={loading} dataSource={data?.rows ?? []}
      pagination={{ total: data?.total, current: offset / 10 + 1, pageSize: 10, showSizeChanger: false,
        onChange: n => page((n - 1) * 10) }} columns={[
        { title: '时间', render: (_, r) => new Date(r.at).toLocaleString() },
        { title: '经办人', dataIndex: 'actor' }, { title: '动作', render: (_, r) => actions[r.action] },
        { title: '通知对象', render: (_, r) => r.evidence.recipient ?? '—' },
        { title: '处理依据', render: (_, r) => r.note || r.evidence.basis },
      ]} />
    {entry.state !== 'resolved' && <Space wrap>
      <Input placeholder="业务凭据和处理说明" value={note} maxLength={240} onChange={e => set(e.target.value)} />
      {can('alert.handle') && entry.mine && entry.state === 'open' &&
        <Button type="primary" disabled={!note.trim() || busy} onClick={() => void submit('CAP-ALR-004',
          { ...change, action: 'handle' })}>登记处理</Button>}
      {can('alert.handle') && entry.state === 'handled' &&
        <Button type="primary" disabled={!note.trim() || busy} onClick={() => void submit('CAP-ALR-004',
          { ...change, action: 'verify' })}>复查解除</Button>}
      {can('alert.configure') && <>
        <Responsible area={{ warehouse_id: filter.warehouse_id, owner_id: filter.owner_id }} kind={filter.kind} select={select} />
        <Button disabled={!recipient || !note.trim() || busy} onClick={() => void submit('CAP-ALR-002',
          { ...change, recipient, action: 'assign' })}>重新分派</Button></>}
    </Space>}
  </Card>;
}
