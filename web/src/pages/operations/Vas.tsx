import { Alert, Button, Card, Checkbox, Input, Pagination, Select, Space, Table, Typography } from 'antd';
import { useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useSession } from '../../app/session-context';
import type { StockPage, StockRow } from '../../api/console';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { OperationForm } from '../../components/console/OperationForm';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { stateLabel } from '../../components/StatusTag';

const names = { check: '检查', label: '贴标', repack: '同位换装', bundle: '简单组合' };
type Op = keyof typeof names;
type Site = { warehouse_id: number; owner_id: number };
type Line = { sku: string; qty: string; lot?: string; serial?: string; hu?: string; uom: string };
type Task = { task_id: number; number: string; operation: Op; instruction: string; state: string;
  location: string; target?: string; rows: Line[]; version: number; assignee?: string; reason?: string;
  problem?: string; proof?: { evidence: string; commands: unknown[]; label?: string } };
const required = (name: string, label: string) => ({ name, label, rules: [{ required: true, message: '请填写' + label }] });
const packing = (op: Op) => op === 'bundle' || op === 'repack';

export function Vas() {
  const { scope, scopeGeneration } = useSession();
  const [params] = useSearchParams();
  const search = params.get('search') || '';
  return scope.warehouseId && scope.ownerId ?
    <Queue key={scopeGeneration + ':' + search} search={search}
      site={{ warehouse_id: scope.warehouseId, owner_id: scope.ownerId }} /> :
    <Alert message="请先选择作业仓库和货主。" />;
}

function Book({ site, done }: { site: Site; done: () => void }) {
  const [op, setOp] = useState<Op>('check');
  const [selected, setSelected] = useState<StockRow[]>([]);
  const [filter, setFilter] = useState<number | null>(null);
  const [page, setPage] = useState(1);
  const stock = useCapabilityRead<StockPage>('CAP-WEB-003',
    { ...site, ...(filter ? { product_id: filter } : {}), offset: (page - 1) * 5, limit: 5 });
  return <Card title="下达增值作业" size="small">
    <Space wrap>
      <Select value={op} style={{ width: 144 }} options={Object.entries(names).map(([value,label]) => ({ value,label }))}
        onChange={value => { setOp(value); setSelected([]); }} />
      <ObjectPicker kind="product" ownerId={site.owner_id} placeholder="按物料查询" value={filter}
        onChange={v => { setFilter(v); setPage(1); }} />
      <Button onClick={stock.reload}>刷新库存</Button>
    </Space>
    <p>{op === 'bundle' ? '选择同位两种以上可混放散件，装入同一空容器。' :
      op === 'repack' ? '选择散件或原容器中的实物，移入同位空容器。' : '选择一条可分配库存。检查及贴标不改变库存或质量状态。'}</p>
    {stock.error && <Alert type="error" message={stock.error} />}
    <Table<StockRow> size="small" rowKey={r => r.location_id + '-' + r.identity_id} scroll={{ x: 640 }}
      dataSource={stock.data?.rows} loading={stock.loading}
      pagination={{ current: page, pageSize: 5, total: stock.data?.total, onChange: setPage, showSizeChanger: false }}
      columns={[{title:'物料',dataIndex:'sku'},{title:'库位',dataIndex:'location_code'},
        {title:'批次 / 序列 / 容器',render:(_,r) => [r.lot_code,r.serial_no,r.hu_code].filter(Boolean).join(' / ') || '散件'},
        {title:'可分配',render:(_,r) => r.allocatable + ' ' + r.uom},
        {title:'操作',render:(_,r) => <Button disabled={Number(r.allocatable) <= 0 || !r.location_code || !r.sku ||
          (op === 'bundle' && !!r.hu_id) || selected.length >= (op === 'bundle' ? 30 : 1) ||
          selected.some(x => x.location_id !== r.location_id || x.identity_id === r.identity_id)}
          onClick={() => setSelected([...selected,r])}>加入作业</Button> }]} />
    {selected.map((r,i) => <p key={r.identity_id}>{i+1} · {r.location_code} · {r.sku} {r.lot_code} {r.serial_no} {r.hu_code}
      <Button type="link" onClick={() => setSelected(selected.filter(s => s !== r))}>移除</Button></p>)}
    {selected[0] && <OperationForm key={op + selected.map(r => r.identity_id).join('-')}
      title={'下达' + names[op]} buttonLabel="填写作业指令" capabilityId="CAP-VAS-002"
      base={{ ...site, action:'book', operation: op, location_id: selected[0].location_id }}
      fields={[required('number','作业号'),required('instruction','现场指令'),
        ...selected.map((r,i) => required('n'+i, (i+1)+' · '+r.sku+' 作业数量（'+r.uom+'）')),
        ...(packing(op) ? [{...required('target_id','同位空容器'), render: () =>
          <ObjectPicker kind="hu" ownerId={site.owner_id} warehouseId={site.warehouse_id} />}] : [])]}
      payload={v => ({number:v.number,instruction:v.instruction,...(packing(op) ? {target_id:v.target_id} : {}),
        rows:selected.map((r,i) => ({identity_id:r.identity_id,qty:v['n'+i]}))})}
      onDone={() => { setSelected([]); done(); void stock.reload(); }} />}
  </Card>;
}

function Work({ task: t, site, done }: { task: Task; site: Site; done: () => void }) {
  const { can, session } = useSession();
  const base = { ...site, task_id:t.task_id, version:t.version };
  const pack = packing(t.operation);
  const label = t.operation === 'label';
  const columns = { sku:'物料编码', qty:'实数', lot:'批号', serial:'序列号', hu:'原容器' };
  const keys = (row: Line) => (Object.keys(columns) as (keyof typeof columns)[]).filter(k => !!row[k]);
  const executable = can('task.execute') && (!pack || (can('task.post') && can('hu.write')));
  const mine = t.state === 'in_progress' && t.assignee === session?.principal_id;
  return <Card size="small" title={names[t.operation] + ' · ' + t.number} extra={stateLabel(t.state)}>
    <Typography.Paragraph>{t.instruction} · {t.assignee || '待认领'}</Typography.Paragraph>
    <p>库位 {t.location}{t.target && ' → 容器 ' + t.target}</p>
    {t.rows.map((r,i) => <p key={i}>{i+1} · {r.sku} {r.qty} {r.uom}
      {r.lot && ' · 批号 '+r.lot}{r.serial && ' · 序列 '+r.serial}{r.hu && ' · 原容器 '+r.hu}</p>)}
    {t.problem && <Alert type="warning" message={'现场异常 · '+t.problem} description="暂停操作，请核查实物。损毁等问题另行登记库存异常。" />}
    {t.reason && <p>取消原因 · {t.reason}</p>}
    {t.proof && <p>完成依据 · {t.proof.evidence} {t.proof.label} · {pack ? t.proof.commands.length+' 行换装过账' : '无库存变动'}</p>}
    <Space wrap>
      {t.state === 'created' && executable && <OperationForm title="认领增值作业" buttonLabel="本人认领"
        capabilityId="CAP-VAS-003" base={{...base,action:'claim'}} fields={[]} description={t.number+' · '+t.instruction} onDone={done}/>}
      {mine && executable && <OperationForm title={'登记'+names[t.operation]} buttonLabel="核实现场"
        capabilityId={pack ? 'CAP-VAS-004' : 'CAP-VAS-003'} base={{...base,action:pack ? 'pack' : 'finish'}}
        description={t.number+' · '+t.instruction+'。逐项扫描或输入现场原码和实数。'}
        fields={[required('location','实扫库位'),...t.rows.flatMap((r,i) => keys(r).map(k =>
          required(k+i, (i+1)+' · '+columns[k]+(k === 'qty' ? '（'+r.uom+'）' : '')))),
          ...(label ? [required('label','复扫已贴物料标签')] : []), ...(pack ? [required('target','实扫目标容器')] : []),
          required('evidence','现场完成依据')]}
        payload={v => ({location:v.location,evidence:v.evidence,...(pack ? {target:v.target} : {}),
          ...(label ? {label:v.label} : {}),observed:t.rows.map((r,i) =>
            Object.fromEntries(keys(r).map(k => [k,v[k+i]])))})} onDone={done}/>}
      {mine && can('task.execute') && <OperationForm title="暂停并报告异常" buttonLabel="现场异常" capabilityId="CAP-VAS-003"
        base={{...base,action:'problem'}} fields={[required('reason','异常情况')]} onDone={done}/>}
      {can('task.write') && ['created','in_progress','exception'].includes(t.state) &&
        <OperationForm title="取消增值作业" buttonLabel="取消作业" capabilityId="CAP-VAS-002"
          base={{...base,action:'cancel'}} fields={[required('reason','取消原因')]} onDone={done}/>}
    </Space>
  </Card>;
}

function Queue({site,search}: {site: Site;search: string}) {
  const { can } = useSession();
  const [term,setTerm] = useState(search);
  const [open,setOpen] = useState(false);
  const [page,setPage] = useState(1);
  const query = useCapabilityRead<{rows: Task[];total: number}>('CAP-VAS-001',
    {...site,...(term ? {search:term} : {}),open_only:open,limit:5,offset:(page-1)*5});
  return <Space direction="vertical" style={{width:'100%'}}>
    {can('task.write') && <Book site={site} done={() => { setOpen(false);setPage(1);setTerm('');void query.reload(); }}/>}
    <Space wrap>
      <Input placeholder="作业号" allowClear value={term} maxLength={64} onChange={e => {setTerm(e.target.value);setPage(1);}}/>
      <Checkbox checked={open} onChange={e => {setOpen(e.target.checked);setPage(1);}}>仅在办</Checkbox>
      <Button loading={query.loading} onClick={query.reload}>刷新作业</Button>
    </Space>
    {query.error && <Alert type="error" message={query.error}/>}
    {query.data?.total === 0 && <p>当前范围未找到匹配作业。</p>}
    {query.data?.rows.map(t => <Work key={t.task_id+'-'+t.version} task={t} site={site} done={query.reload} />)}
    <Pagination simple hideOnSinglePage current={page} pageSize={5} total={query.data?.total} onChange={setPage}/>
  </Space>;
}
