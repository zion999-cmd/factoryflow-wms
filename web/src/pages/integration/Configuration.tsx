import { Alert, Button, Card, Checkbox, Collapse, Input, Select, Space, Table, Typography } from 'antd';
import { useState } from 'react';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import type { Rows } from '../dashboard/riskCatalog';
import { Facts } from './IntegrationPage';
import { fields, labels, read, type Commit, type Context, type Data, type Envelope } from './model';

type Paths = Record<string, string>;
type Demand = { external_ref: string; demand_id: string; role?: 'authority' | 'reference' };
type Mapping = { demand_links?: Demand[]; header?: Paths; fields?: Paths; items?: Paths; codes?: Record<string, Paths>;
  time_format?: string; defaults?: { priority?: string } };
type Template = { template: string; mapping: Mapping; warehouse: string; owner: string; version: number };
type Release = { version: number; actor: string; published_at: string; mapping: Mapping; enabled: boolean; note: string };
type Preview = { digest: string; impact: Record<string, [number, number]>; sample: Envelope };
type Props = { ctx: Context; busy: boolean; commit: Commit };
const sections = [
  { value: 'header', label: '信封', keys: 'schema_version source target warehouse owner message_id idempotency_key occurred_at correlation_id causation_id type action external_ref revision data' },
  { value: 'fields', label: '业务内容', keys: 'lines required_at destination priority custody reason expected_at inbound_ref task_ref unit_ref position observation as_of' },
  { value: 'items', label: '明细行', keys: 'line_ref material unit required_qty expected_qty inbound_line lot quality bucket on_hand' },
  { value: 'codes', label: '编码转换', keys: 'type action warehouse owner material unit destination priority custody observation quality bucket position' },
] as const;
type Section = typeof sections[number];
type Rule = { section: Section; target: string; source: string; code?: string };
function rules(m: Mapping): Rule[] {
  const rows: Rule[] = [];
  for (const section of sections) {
    if (section.value === 'codes') {
      for (const [target, dict] of Object.entries(m.codes ?? {}))
        for (const [source, code] of Object.entries(dict)) rows.push({ section, target, source, code });
    } else for (const [target, source] of Object.entries(m[section.value] ?? {})) rows.push({ section, target, source });
  }
  return rows;
}

function Editor({ mapping, change }: { mapping: Mapping; change: (m: Mapping) => void }) {
  const [section, choose] = useState<Section>(sections[0]);
  const [target, select] = useState<string>();
  const [source, enter] = useState('');
  const [code, convert] = useState('');
  const coded = section.value === 'codes';
  const update = (row: Rule, remove = false) => {
    const m = { ...mapping };
    const part = row.section.value;
    if (part === 'codes') {
      const pairs = { ...m.codes?.[row.target], [row.source]: row.code ?? '' };
      if (remove) delete pairs[row.source];
      m.codes = { ...m.codes, [row.target]: pairs };
      if (!Object.keys(pairs).length) delete m.codes[row.target];
    } else {
      const paths = { ...m[part], [row.target]: row.source };
      if (remove) delete paths[row.target];
      m[part] = paths;
    }
    change(m);
    enter('');
    convert('');
  };
  return <>
    <Space wrap>
      <Select aria-label="映射区域" value={section.value} options={[...sections]} style={{ width: 120 }}
        onChange={v => { choose(sections.find(s => s.value === v)!); select(undefined); }} />
      <Select aria-label="规范字段" placeholder="规范字段" value={target} style={{ width: 146 }}
        options={section.keys.split(' ').map(value => ({ value, label: fields[value] }))} onChange={select} />
      <Input placeholder={coded ? '外部编码' : '来源路径，如 event.id'} value={source} maxLength={96}
        onChange={e => enter(e.target.value)} />
      {coded && <Input value={code} maxLength={64} placeholder="目标编码" onChange={e => convert(e.target.value)} />}
      <Button disabled={!target || !source || (coded && !code)}
        onClick={() => update({ section, target: target!, source, code })}>更新规则</Button>
      <Select aria-label="时间格式" style={{ width: 157 }} value={mapping.time_format ?? 'iso'}
        onChange={v => change({ ...mapping, time_format: v })}
        options={[{ value: 'iso', label: '带时区标准时间' }, { value: 'compact_utc', label: '十四位世界时' }]} />
      <Select aria-label="缺省优先级" placeholder="优先级必填" style={{ width: 144 }} allowClear
        value={mapping.defaults?.priority} onChange={priority => change({ ...mapping, defaults: { priority } })}
        options={['normal', 'urgent'].map(value => ({ value, label: '默认' + labels[value] }))} />
    </Space>
    <Table<Rule> size="small" pagination={{ pageSize: 8 }} dataSource={rules(mapping)}
      rowKey={r => JSON.stringify([r.section.value, r.target, r.source])} columns={[
        { title: '区域', render: (_, r) => r.section.label }, { title: '字段', render: (_, r) => fields[r.target] },
        { title: '来源', dataIndex: 'source' }, { title: '目标编码', dataIndex: 'code' },
        { title: '操作', render: (_, r) => <Button onClick={() => update(r, true)}>移除</Button> },
      ]} locale={{ emptyText: '使用规范字段，不作转换' }} />
  </>;
}

function Sample({ title, change }: { title: string; change: (data?: Data) => void }) {
  const [error, show] = useState(false);
  return <label>{title} <input type="file" accept=".json" aria-label={title} onChange={async e => {
    const file = e.target.files?.[0];
    show(false);
    change();
    if (!file) return;
    try {
      if (file.size > 262144) throw Error();
      const data = JSON.parse(await file.text());
      if (data === null || typeof data !== 'object' || Array.isArray(data)) throw Error();
      change(data);
    } catch { show(true); }
  }} />{error && <Typography.Text type="danger">请使用不超过 256 KiB 的对象文件。</Typography.Text>}</label>;
}

const roles = [{ value: 'authority', label: '主报，可办理工单' }, { value: 'reference', label: '参照，禁止执行' }];
function DemandLinks({ mapping, change }: { mapping: Mapping; change?: (m: Mapping) => void }) {
  const links = mapping.demand_links ?? [];
  const set = (next: Demand[]) => {
    const copy = { ...mapping };
    if (next.length) copy.demand_links = next;
    else delete copy.demand_links;
    change?.(copy);
  };
  const update = (i: number, fields: Partial<Demand>) =>
    set(links.map((r, index) => index === i ? { ...r, ...fields } : r));
  if (!change && !links.length) return null;
  return <Space direction="vertical">
    {change && <>
      <Typography.Text>同仓同货主接入多个生产来源时，先登记主报，再登记参照。未核实的需求暂停办理。</Typography.Text>
      <Button disabled={links.length >= 500}
        onClick={() => set([...links, { external_ref: '', demand_id: '' }])}>追加需求关联</Button>
    </>}
    {links.map((row, i) => change ? <Space key={i} wrap>
      <Input aria-label="来源单号" placeholder="映射后的外部单号" maxLength={64}
        value={row.external_ref} onChange={e => update(i, { external_ref: e.target.value })} />
      <Input aria-label="统一需求号" placeholder="实施确认的统一需求号" maxLength={64}
        value={row.demand_id} onChange={e => update(i, { demand_id: e.target.value })} />
      <Select aria-label="来源职责" style={{ width: 200 }} placeholder="选择已核实的职责"
        value={row.role} options={roles} onChange={role => update(i, { role })} />
      <Button onClick={() => set(links.filter((_, index) => index !== i))}>移除此行</Button>
    </Space> : <div key={i}>来源单号 {row.external_ref} · 统一需求号 {row.demand_id} · {roles.find(r => r.value === row.role)?.label}</div>)}
    {links.length > 0 && <Alert type="warning" message="仅追加本批关联。已发布的归属不能通过删行、停用或回退映射取消。请核对统一需求号及主报依据。" />}
  </Space>;
}

export function Configuration(props: Props) {
  const { ctx } = props;
  const templates = useCapabilityRead<Rows<Template>>(read, { ...ctx, action: 'templates' });
  const [offset, page] = useState(0);
  const history = useCapabilityRead<Rows<Release>>(read, templates.data?.rows[0]?.version ?
    { ...ctx, action: 'releases', offset, limit: 5 } : null);
  const [restore, set] = useState<Release>();
  const [mapping, change] = useState<Mapping>({});
  const [sample, put] = useState<Data>();
  const [negative, reject] = useState<Data>();
  const [enabled, toggle] = useState(true);
  const [note, edit] = useState('');
  const [proposal, preview] = useState<string>();
  const current = templates.data?.rows[0];
  if (!current) return templates.error ? <Alert type="error" message={templates.error} /> : null;
  const request = { ...ctx, version: current.version, enabled, sample, negative, ...(restore ? { restore: restore.version } : { mapping }) };
  const signature = JSON.stringify(request);
  return <Card title={ctx.peer + ' · ' + current.warehouse + ' / ' + current.owner} size="small"
    extra={current.version ? '当前第 ' + current.version + ' 版' : '尚未发布'}>
    <Space direction="vertical" style={{ width: '100%' }}>
      <Typography.Text>未覆盖的路径按规范字段读取。编码表一经设置，仅接受表内值。正反例请使用已脱敏的业务文件。</Typography.Text>
      <Space wrap>
        {templates.data?.rows.map(t => <Button key={t.template} onClick={() => { change(t.mapping); set(undefined); }}>
          {t.template === 'canonical' ? '规范格式' : '伙伴格式'}</Button>)}
        <Checkbox checked={enabled} onChange={e => toggle(e.target.checked)}>允许交换</Checkbox>
      </Space>
      {restore ? <Alert message={'恢复第 ' + restore.version + ' 版映射，发布后将生成新版本。'} /> :
        <Editor mapping={mapping} change={change} />}
      {ctx.kind === 'production' && <DemandLinks mapping={restore?.mapping ?? mapping} change={restore ? undefined : change} />}
      <Sample title="正例文件" change={put} />
      <Sample title="反例文件" change={reject} />
      <Space wrap><Input value={note} placeholder="变更依据" maxLength={240} onChange={e => edit(e.target.value)} />
        <Button disabled={!sample || !negative || props.busy ||
          (restore?.mapping ?? mapping).demand_links?.some(r => !r.external_ref || !r.demand_id || !r.role)} onClick={() => preview(signature)}>校验并预览</Button></Space>
      {proposal === signature && <Impact key={signature} {...props} request={request} note={note.trim()} />}
      {history.error && <Alert type="error" message={history.error} />}
      {current.version > 0 && <Collapse items={[{ key: 'history', label: '版本历史与回退', children:
        <Table<Release> size="small" rowKey="version" dataSource={history.data?.rows ?? []}
          pagination={{ pageSize: 5, total: history.data?.total, current: offset / 5 + 1,
            showSizeChanger: false, onChange: n => page((n-1)*5) }} columns={[
            { title: '版本', dataIndex: 'version' }, { title: '状态', render: (_, r) => r.enabled ? '启用' : '停用' },
            { title: '发布人', dataIndex: 'actor' }, { title: '依据', dataIndex: 'note' },
            { title: '发布时间', render: (_, r) => new Date(r.published_at).toLocaleString() },
            { title: '操作', render: (_, r) => <Space><Button onClick={() => { change(r.mapping); set(undefined); }}>载入编辑</Button>
              <Button onClick={() => set(r)}>恢复此版映射</Button></Space> },
          ]} /> }]} />}
    </Space>
  </Card>;
}

function Impact({ request, note, busy, commit }: Props & { request: Data; note: string }) {
  const { data, error, reload } = useCapabilityRead<Preview>(read, { ...request, action: 'preview' });
  return <Space direction="vertical" style={{ width: '100%' }}>
    {error && <Alert type="error" message={error} />}
    {data && <>
      <Typography.Text strong>正例通过，反例已拒绝。{data.sample.external_ref} · {labels[data.sample.action]}
        · 第 {data.sample.revision} 版 · 拟{request.enabled ? '启用' : '停用'}交换</Typography.Text>
      <Facts data={data.sample.data} />
      {request.mapping != null && <DemandLinks mapping={request.mapping as Mapping} />}
      <div>原消息保留接收时的映射。停用期间中断拉取与签收。按消息与反馈分别列示。
        {Object.entries(data.impact).map(([s, [n]]) => labels[s] + ' ' + n).join('，')}</div>
      <Button type="primary" disabled={!note || busy} onClick={() => void commit('CAP-IGW-003',
        { ...request, action: 'publish', digest: data.digest, note })}>确认发布</Button>
    </>}
    <Button onClick={() => void reload()}>重新预览</Button>
  </Space>;
}
