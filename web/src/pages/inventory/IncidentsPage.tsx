import { Alert, Button, Card, Drawer, Input, Select, Space, Table, Tag, Typography, message } from 'antd';
import { useState } from 'react';
import { Link, useSearchParams, useLocation } from 'react-router-dom';
import { useSession } from '../../app/session-context';
import { invokeRead } from '../../api/commands';
import type { StockRow, PutawayDemandRow } from '../../api/console';
import { useSubmission } from '../../api/submission';
import { describeError } from '../../api/errors';
import { Page } from '../../components/Page';
import { StatusTag } from '../../components/StatusTag';
import { ApprovalAction } from '../../components/console/ApprovalAction';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { OperationForm } from '../../components/console/OperationForm';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { useConsoleQuery } from '../../components/console/useConsoleQuery';
import { usePageBusinessContext } from '../../copilot/page-context';
import { actions, categories, decisions, options, stages, states, visibleActions, work,
  type Detail, type Event, type Incident } from './incidentFacts';

const read = 'CAP-INC-001';
const write = 'CAP-INC-002';
const rules = [{ required: true, message: '请填写此项' }];
const evidence = (label: string) => [
  { name: 'note', label, rules, render: () => <Input.TextArea maxLength={240} /> },
  { name: 'evidence', label: '凭据或关联单号', rules, render: () => <Input maxLength={120} /> },
];
const time = (value: string) => new Date(value).toLocaleString();

export function ReportIncident({ row, done }: { row: StockRow | PutawayDemandRow; done: () => void }) {
  const { canAll } = useSession();
  const receiving='flow' in row && row.flow?.target==='investigated'?row:undefined;
  if (!canAll(work) || !row.owner_id || !(Number('on_hand' in row?row.on_hand:receiving?.qty) > 0)) return null;
  return <OperationForm clearOnClose title="登记异常" buttonLabel="登记异常" capabilityId={write}
    buttonProps={{ size: 'small' }}
    description={<>{row.owner_code} · {row.sku} · {row.location_code} · 批次 {row.lot_code ?? '无'} ·
      序列 {row.serial_no ?? '无'} · 容器 {row.hu_code ?? '散件'}。提交将冻结影响数量，在手不变。请到库存异常跟进。</>}
    base={{ action: 'report', warehouse_id: row.warehouse_id, owner_id: row.owner_id,
      location_id: row.location_id, identity_id: row.identity_id,
      ...(receiving?{demand_id:receiving.id,flow_version:receiving.flow?.version}:{}) }}
    fields={[
      { name: 'reference', label: '发现单号', rules, render: () => <Input maxLength={64} /> },
      { name: 'stage', label: '发现环节', rules, initialValue:receiving?'receiving':undefined, render: () => <Select disabled={!!receiving} options={options(stages)} /> },
      { name: 'category', label: '异常类别', rules, render: () => <Select options={options(categories)} /> },
      { name: 'qty', label: '影响数量', rules, initialValue:receiving?.qty, render: () => <Input readOnly={!!receiving} addonAfter={row.uom} /> },
      ...evidence('发现情况'),
    ]} onDone={done} />;
}

function Repack({ row, done }: { row: Detail; done: () => void }) {
  return <OperationForm clearOnClose title="确认实际换装" buttonLabel="确认实际换装"
    capabilityId="CAP-INC-004" buttonProps={{ size: 'small', type: 'primary' }}
    description={row.reference + ' · ' + row.sku + ' · ' + row.qty + ' ' + row.uom +
      '。按本案数量一次换入同位空容器。请在现场核实并扫描，质量状态保持不变。'}
    base={{ incident_id: row.id, version: row.version }} fields={[
      { name: 'location', label: '扫描原库位', rules },
      ...(row.hu ? [{ name: 'source', label: '扫描原容器', rules }] : []),
      ...(row.serial ? [{ name: 'serial', label: '扫描序列号', rules }] : []),
      { name: 'target_id', label: '目标空容器', rules, render: () =>
        <ObjectPicker kind="hu" ownerId={row.owner_id} warehouseId={row.warehouse_id} /> },
      { name: 'target', label: '扫描目标容器', rules }, ...evidence('实际换装说明'),
    ]} onDone={done} />;
}

export function DetailPanel({ id, reload }: { id: number; reload: () => void }) {
  const { canAll, can, session } = useSession();
  const { write: submit } = useSubmission();
  const { data, error, loading, reload: refresh } = useCapabilityRead<{ rows: Detail[] }>(read, { incident_id: id });
  const row = data?.rows.find(r => r.id === id);
  if (error) return <Alert type="error" message={error} />;
  if (loading) return <>正在核对原案…</>;
  if (!row) return <Alert type="warning" message="当前范围无法查看原案。" />;
  const actor = session?.principal_id ?? '';
  const done = () => { void refresh(); reload(); };
  const allowed = visibleActions(row, actor, canAll(work), can('incident.decide'));
  return <Space key={row.version} direction="vertical" style={{ width: '100%' }} size="middle">
    <Space wrap>
      <Typography.Title level={4}>{row.reference}</Typography.Title>
      <Tag color={row.state === 'closed' ? 'green' : 'gold'}>{states[row.state]}</Tag>
      第 {row.version} 版 · 责任人 {row.responsible}
      <Button size="small" onClick={done}>刷新原案</Button>
    </Space>
    <Card size="small" title={stages[row.stage] + ' · ' + categories[row.category]}>
      {row.warehouse} · {row.owner} · {row.location} · {row.sku} · {row.qty} {row.uom}
      <div>登记时批次 {row.lot ?? '无'} · 序列 {row.serial ?? '无'} · 容器 {row.hu ?? '散件'} ·
        <StatusTag state={row.quality} /></div>
      {row.replacement && <div>实际换入容器 {row.replacement}</div>}
      {row.document && <div>核销单号 {row.document}</div>}
    </Card>
    {row.state === 'posted' && <Alert type="warning" showIcon message="已完成库存扣减。请核实实物去向并记录现场凭据。" />}
    {row.state === 'investigated' && !allowed.includes('restore') &&
      <Alert type="info" message="等待登记人、调查人和责任人以外的授权人员判定。" />}
    <Space wrap>
      {allowed.includes('package') && can('hu.write') && <Repack row={row} done={done} />}
      {allowed.filter(action => actions[action] && action !== 'package').map(action => <OperationForm key={action} clearOnClose title={actions[action] ?? "处理异常"}
        buttonLabel={actions[action]} buttonProps={{ size: 'small', danger: action === 'scrap' }}
        description={row.reference + ' · ' + row.sku + ' · ' + row.qty + ' ' + row.uom +
          (action === 'scrap' ? '。判定后仍需申请独立审批并核销。' :
            action === 'recover' ? '。仅解除本案冻结，原质量与其他保护不变。' : '')}
        capabilityId={decisions.has(action) ? 'CAP-INC-003' : write}
        base={{ action, incident_id: row.id, version: row.version }}
        fields={evidence(action === 'dispose' ? '实际去向及交接情况' : '处理说明')} onDone={done} />)}
    </Space>
    {row.scrap && actor === row.responsible && canAll([...work, 'return.scrap']) &&
      <ApprovalAction capabilityId="CAP-RET-004" payload={row.scrap} resumeId={row.resume_id}
        label="申请报废审批" executeLabel="批准后核销"
        description="核销按本版实物及数量扣减库存。更正判定请先退回重查。"
        onExecute={async (approvalToken, payload) => {
          const result = await submit('CAP-RET-004', payload, { approvalToken });
          if (result.kind === 'done') done();
          else if (result.kind === 'refused') message.error(describeError(result.error));
          else message.warning('提交结果待核实，请查询提交记录并刷新原案。');
        }} />}
    <Table<Event> rowKey="version" size="small" pagination={false} dataSource={row.history}
      columns={[
        { title: '时间', dataIndex: 'at', render: time },
        { title: '操作', render: (_, e) => actions[e.action] },
        { title: '经办', dataIndex: 'actor' },
        { title: '说明', dataIndex: 'note' },
        { title: '凭据', dataIndex: 'evidence', width: 170 },
      ]} />
  </Space>;
}

function Cases() {
  const { scope } = useSession();
  const [params]=useSearchParams();
  const field=useLocation().pathname.startsWith('/pda/');
  const [selected, select] = useState<number>();
  const query = useConsoleQuery(async (token, filters) =>
    (await invokeRead<{ rows: Incident[]; total: number }>(token, read,
      { ...filters, owner_id: scope.ownerId ?? undefined })).result, {initial:{search:params.get('search')||undefined}});
  return <Card title="库存异常台账" size="small" extra={<Link to={field?"/pda/balances":"/inventory"}>从库存查询登记</Link>}>
    <Space wrap style={{ marginBottom: 12 }}>
      <Input.Search defaultValue={params.get('search')??''} placeholder="发现单号、物料或责任人" allowClear maxLength={64} style={{ width: 245 }}
        onSearch={search => query.apply({ ...query.applied, search })} />
      <Select allowClear placeholder="全部状态" style={{ width: 165 }} options={options(states)}
        onChange={state => query.apply({ ...query.applied, state })} />
      <Select allowClear placeholder="全部类别" style={{ width: 160 }} options={options(categories)}
        onChange={category => query.apply({ ...query.applied, category })} />
    </Space>
    {query.error && <Alert type="error" message={query.error} />}
    <Table<Incident> rowKey="id" size="small" loading={query.loading} dataSource={query.rows.rows ?? []}
      pagination={{ total: query.total, current: query.page + 1, pageSize: query.pageSize,
        onChange: p => query.setPage(p - 1), showSizeChanger: false, showTotal: n => '共 ' + n + ' 张' }}
      columns={[
        { title: '发现单号', render: (_, r) => <Button type="link" onClick={() => select(r.id)}>{r.reference}</Button> },
        { title: '登记时间', dataIndex: 'created_at', render: time },
        { title: '仓库 / 货主', render: (_, r) => r.warehouse + ' / ' + r.owner },
        { title: '物料 / 库位', render: (_, r) => r.sku + ' / ' + r.location },
        { title: '影响数量', render: (_, r) => r.qty + ' ' + r.uom },
        { title: '类别', render: (_, r) => categories[r.category] },
        { title: '状态', render: (_, r) => states[r.state] },
        { title: '责任人', dataIndex: 'responsible' },
      ]} />
    <Drawer title="异常调查与处置" width="min(980px, 95vw)" open={!!selected} onClose={() => select(undefined)}>
      {selected && <DetailPanel key={selected} id={selected} reload={query.reload} />}
    </Drawer>
  </Card>;
}

export function IncidentsPage() {
  const { scopeGeneration, scope, canAll } = useSession();
  usePageBusinessContext({ module: 'incidents', warehouseId: scope.warehouseId, ownerId: scope.ownerId });
  return <Page title="库存异常" breadcrumb={['仓储作业', '库存异常']}
    description="按发现单追踪实物保护、调查、判定、库存核销和实际处置。">
    {canAll(['incident.read', 'stock.read']) ? <Cases key={scopeGeneration} /> :
      <Alert type="warning" message="请先核实库存和异常查询权限。" />}
  </Page>;
}
