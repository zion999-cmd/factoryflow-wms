import { Alert, Button, Card, Checkbox, Collapse, Descriptions, Input, Select, Space, Table, Tag } from 'antd';
import { useState } from 'react';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import { describeError } from '../../api/errors';
import { useSubmission } from '../../api/submission';
import { useSession } from '../../app/session-context';
import { Page } from '../../components/Page';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { OwnerChoice } from '../dashboard/RiskDesk';
import type { Rows } from '../dashboard/riskCatalog';
import { allowed, fields, labels, phases, read, types, valueOf, type Commit, type Content, type Context,
  type Detail, type Filter, type Message, type Topic } from './model';
import { Configuration } from './Configuration';

type Peer = { peer: string; name?: string; enabled?: boolean; version?: number; available?: boolean };
const actionLabels: Record<string, string> = { process: '执行本版', reject: '拒绝本版', refresh: '同步实绩', resolve: '复查库存' };
const errors: Record<string, string> = {
  CONFLICT: '请核实原单号、审批、版本和可用余量。', VALIDATION_ERROR: '请核对物料、单位、时间和目标位置。',
  DEMAND_UNVERIFIED: '生产需求归属未核实，请联系实施岗登记主报或参照后重试。',
  DEMAND_REFERENCE: '仅参照来源，已拒绝执行。请在主报来源核实工单。',
  DEMAND_LEGACY: '在办工单归属未核清，请先核实原工单与主报的关联。',
  MISSING_REVISION: '先补齐缺失的前序业务版本，再重试。', REJECTED: '如需更正，请使用新消息号和防重复标识。',
};
export function IntegrationPage() {
  const { scopeGeneration, can } = useSession();
  const location = useLocation();
  const entries = types.filter(t => can(t.read));
  return <Page title="集成中心" description="外部计划经岗位确认后执行。单据下达、实际过账和对端签收分别核对。">
    {entries.length && can('integration.read') ? <Center key={scopeGeneration + location.key} choices={entries} /> :
      <Alert type="warning" message="请核对集成及原业务查询权限。" />}
  </Page>;
}

function Center({ choices }: { choices: Topic[] }) {
  const { scope, can } = useSession();
  const [query] = useSearchParams();
  const [kind, choose] = useState(choices.find(x => x.value === query.get('kind')) ?? choices[0]!);
  const [owner, change] = useState(scope.ownerId ?? (Number(query.get('owner')) || null));
  const [setup, manage] = useState(false);
  const area = owner && scope.warehouseId ? { owner_id: owner, warehouse_id: scope.warehouseId, kind: kind.value } : null;
  const linked = area && area.owner_id === Number(query.get('owner')) && kind.value === query.get('kind');
  return <Space direction="vertical" style={{ width: '100%' }}>
    <Card size="small"><Space wrap>
      <OwnerChoice owner={owner} change={change} />
      <Select style={{ width: 160 }} aria-label="业务通道" value={kind.value} options={choices}
        onChange={v => choose(choices.find(x => x.value === v)!)} />
      {can('integration.configure') && <Checkbox checked={setup} onChange={e => manage(e.target.checked)}>配置路由</Checkbox>}
      <Link to={kind.path}>前往原业务</Link>
    </Space></Card>
    {area ? <Channels key={JSON.stringify([area, setup])} area={area} kind={kind} setup={setup}
      initial={linked ? query.get('peer') : null} target={linked ? query.get('message') : null} /> :
      <Alert message="请选择仓库和货主。" />}
  </Space>;
}

function Channels({ area, kind, setup, initial, target }: {
  area: Filter; kind: Topic; setup: boolean; initial: string | null; target: string | null;
}) {
  const [search, find] = useState(initial ?? '');
  const [offset, move] = useState(0);
  const [peer, select] = useState(initial);
  const [generation, reload] = useState(0);
  const [notice, show] = useState('');
  const { write, busy } = useSubmission();
  const list = useCapabilityRead<Rows<Peer>>(read,
    { ...area, action: setup ? 'services' : 'routes', search, limit: 6, offset });
  const commit: Commit = async (cid, data) => {
    if (busy) return;
    show('');
    const result = await write(cid, { ...area, peer, ...data });
    if (result.kind === 'done') {
      reload(n => n + 1);
      void list.reload();
    } else show(result.kind === 'refused' ? describeError(result.error) : '结果尚未确认，请在提交记录核实。');
  };
  return <>
    <Card size="small" title={setup ? '已授权的服务账号' : '已发布的来源'} extra={<Input.Search allowClear
      maxLength={64} defaultValue={search} placeholder="搜索来源账号" onSearch={s => { find(s); move(0); }} />}>
      {list.error && <Alert type="error" message={list.error} />}
      <Table<Peer> rowKey="peer" size="small" loading={list.loading} dataSource={list.data?.rows ?? []}
        pagination={{ pageSize: 6, total: list.data?.total, current: offset / 6 + 1,
          showSizeChanger: false, onChange: n => move((n - 1) * 6) }} columns={[
          { title: '来源', dataIndex: 'peer' },
          { title: setup ? '账号名称' : '路由状态', render: (_, p) => setup ? p.name :
            <Tag color={p.enabled && p.available ? 'green' : 'orange'}>第 {p.version} 版 · {!p.enabled ? '停用' :
              p.available ? '允许交换' : '需核实服务授权'}</Tag> },
          { title: '操作', render: (_, p) => <Button disabled={busy} onClick={() => { select(p.peer); show(''); }}>
            {setup ? '设置映射' : '查看消息'}</Button> },
        ]} />
    </Card>
    {notice && <Alert type="warning" message={notice} />}
    {peer && (setup ? <Configuration key={peer + generation} ctx={{ ...area, peer }} busy={busy} commit={commit} /> :
      <Messages key={peer} ctx={{ ...area, peer }} target={peer === initial ? target : null} kind={kind}
        busy={busy} commit={commit} generation={generation} />)}
  </>;
}

function Messages({ ctx, kind, target, generation, busy, commit }: {
  ctx: Context; kind: Topic; target: string | null; generation: number; busy: boolean; commit: Commit;
}) {
  const [search, find] = useState(target ?? '');
  const [state, filter] = useState<string>();
  const [offset, page] = useState(0);
  const [current, select] = useState(target);
  const [tick, refresh] = useState(0);
  return <>
    <Card title={ctx.peer + ' · 消息记录'} size="small">
      <Space wrap>
        <Input.Search allowClear maxLength={64} defaultValue={search} placeholder="外部单号或消息号"
          onSearch={s => { find(s); page(0); select(null); }} />
        <Select allowClear style={{ width: 160 }} value={state} placeholder="全部处理状态"
          options={Object.entries(phases).map(([value, label]) => ({ value, label }))}
          onChange={v => { filter(v); page(0); select(null); }} />
        <Button onClick={() => refresh(n => n + 1)}>刷新消息</Button>
      </Space>
      <Listing key={generation + '-' + tick} query={{ ...ctx, action: 'messages', offset, search, state, limit: 10 }}
        offset={offset} page={n => { page(n); select(null); }} select={select} />
    </Card>
    {current && <Inspector key={JSON.stringify([current, generation, tick])}
      ctx={ctx} message={current} kind={kind} busy={busy} commit={commit} />}
  </>;
}

function Listing({ query, offset, page, select }: {
  query: Content; offset: number; page: (n: number) => void; select: (m: string) => void;
}) {
  const list = useCapabilityRead<Rows<Message>>(read, query);
  return <>
    {list.error && <Alert message={list.error} type="error" />}
    <Table<Message> rowKey="message_id" size="small" scroll={{ x: 'max-content' }} loading={list.loading}
      dataSource={list.data?.rows ?? []} pagination={{ pageSize: 10, total: list.data?.total,
        current: offset / 10 + 1, showSizeChanger: false, onChange: n => page((n - 1) * 10) }} columns={[
        { title: '外部单号', dataIndex: 'external_ref' }, { title: '消息号', dataIndex: 'message_id' },
        { title: '外部版本', dataIndex: 'revision' }, { title: '动作', render: (_, r) => labels[r.action] },
        { title: '状态', render: (_, r) => phases[r.state] }, { title: '待签收', dataIndex: 'outstanding' },
        { title: '接收时间', render: (_, r) => new Date(r.received_at).toLocaleString() },
        { title: '操作', render: (_, r) => <Button onClick={() => select(r.message_id)}>核对消息</Button> },
      ]} />
  </>;
}

export function Facts({ data }: { data: Content }) {
  const cols = Array.from(new Set(data.lines?.flatMap(r => Object.keys(r)) ?? []));
  return <>
    <Descriptions bordered size="small" items={Object.entries(data).filter(([k]) => k !== 'lines' && fields[k])
      .map(([k, v]) => ({ key: k, label: fields[k], children: valueOf(k, v) }))} />
    {data.lines && <Table size="small" rowKey="line_ref" dataSource={data.lines} scroll={{ x: 'max-content' }}
      pagination={{ pageSize: 10 }} columns={cols.map(k => ({ title: fields[k], key: k,
        render: (_, row) => valueOf(k, row[k]) }))} />}
  </>;
}

function Inspector({ ctx, message, kind, busy, commit }: {
  ctx: Context; message: string; kind: Topic; busy: boolean; commit: Commit;
}) {
  const { can } = useSession();
  const [reason, set] = useState('');
  const { data: d, loading, error } = useCapabilityRead<Detail>(read, { ...ctx, action: 'detail', message_id: message });
  if (loading || !d) return error ? <Alert type="error" message={error} /> : null;
  const authority = can('integration.process') && (!kind.write || can(kind.write));
  const button = (action: string, label: string, event?: string) => authority && <Button key={action}
    disabled={busy || !reason.trim()} danger={action === 'reject'} onClick={() => void commit('CAP-IGW-004',
      { action, event, message_id: message, version: d.version, note: reason.trim() })}>{label}</Button>;
  return <Card size="small" title={message + ' · ' + phases[d.state]} extra={'映射第 ' + d.mapping_version + ' 版'}>
    <Space direction="vertical" style={{ width: '100%' }}>
      <div>{d.external_ref} · 第 {d.revision} 版 · {labels[d.action]} · 已尝试 {d.attempts} 次</div>
      {d.demand && <div>统一需求号 {d.demand.demand_id} · {d.demand.role === 'authority' ? '主报' : '仅参照'}
        {' · '}归属登记第 {d.demand.mapping_version} 版</div>}
      {d.authority && <div>主报来源 {d.authority.source} · 外部单号 {d.authority.external_ref}
        {d.authority.number ? ' · 最新生效第 ' + d.authority.revision + ' 版 · 工单 ' + d.authority.number
          : ' · 暂无生效工单'}</div>}
      {d.reason && <Alert type="warning" message={errors[d.reason] ?? '请核对业务依据后再操作。'} />}
      <Facts data={d.envelope.data} />
      {authority && <Space wrap>
        <Input value={reason} onChange={e => set(e.target.value)} maxLength={240} placeholder="处理或复查依据" />
        {allowed(d, kind.value).map(a => button(a, a === 'process' && d.attempts ? '重新执行' : actionLabels[a]!))}
      </Space>}
      {d.events.map((e, i) => <Card size="small" key={e.payload.message_id}
        title={new Date(e.payload.occurred_at).toLocaleString() + ' · ' + phases[e.payload.data.state]}
        extra={e.confirmed ? '已签收' : e.delivered ? '投递待确认' : '待投递'}>
        <Space direction="vertical" style={{ width: '100%' }}>
          <div>投递 {e.attempts} 次 · {e.comparison ? labels[e.comparison] : '未对账'}{i === 0 && ' · 最近反馈'}</div>
          {e.payload.data.feedback && <Facts data={e.payload.data.feedback} />}
          {e.comparison === 'review' && button('verify', '复查更正结果', e.payload.message_id)}
          {e.checks.length > 0 && <Collapse items={e.checks.map((check, n) => ({
            key: n, label: labels[check.state] + ' · ' + check.actor + ' · ' + new Date(check.at).toLocaleString(),
            children: <>{check.note}{check.changes?.map(x => <Tag key={x.line_ref + '-' + x.field}>
              {x.line_ref} {fields[x.field]}</Tag>)}{check.observed && <Facts data={check.observed} />}</>,
          }))} />}
        </Space>
      </Card>)}
    </Space>
  </Card>;
}
