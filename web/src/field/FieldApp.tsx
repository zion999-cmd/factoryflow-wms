import { HuWorkbench, InventoryPage } from '../pages/inventory/InventoryPage';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Alert, Button, Empty, Input, Pagination, Select, Tag } from 'antd';
import { BarcodeOutlined, HomeOutlined, LogoutOutlined, SyncOutlined } from '@ant-design/icons';
import { Link, Route, Routes, useSearchParams, useLocation } from 'react-router-dom';
import { useSession } from '../app/session-context';
import { NAV_ITEMS } from '../app/navigation';
import { useCapabilityRead } from '../components/console/useCapabilityRead';
import { PendingCommandsBar } from '../components/PendingCommandsBar';
import { kindLabel, stateLabel } from '../components/StatusTag';
import { type TaskRow, type ConsolePage, type StockRow, loadPicker } from '../api/console';
import { useSubmission } from '../api/submission';
import { describeError } from '../api/errors';
import { usePageBusinessContext } from '../copilot/page-context';
import { InboundPage } from '../pages/inbound/InboundPage';
import { PutawayPage, TaskOperations } from '../pages/inbound/PutawayPage';
import { InspectionPage } from '../pages/inbound/InspectionPage';
import { ProductionPage } from '../pages/production/ProductionPage';
import { IncidentsPage } from '../pages/inventory/IncidentsPage';
import { Vas } from '../pages/operations/Vas';
import { OperationsPage } from '../pages/operations/OperationsPage';
import { OutboundPage } from '../pages/outbound/OutboundPage';
import { CountingPage } from '../pages/counting/CountingPage';
import { ReversePage } from '../pages/reverse/ReversePage';
import './field.css';

const stations = [
  ['inbound', '收货登记', InboundPage], ['putaway', '上架执行', PutawayPage],
  ['inspection', '质量检验', InspectionPage], ['outbound', '拣配 · 复核 · 发运', OutboundPage],
  ['inventory', '容器 · 载具 · 换装', HuWorkbench],
  ['operations', '移库 · 补货 · 调拨', OperationsPage], ['counting', '盘点作业', CountingPage],
  ['production', '生产供料与退料', ProductionPage], ['reverse', '退货交接', ReversePage],
  ['incidents', '异常上报', IncidentsPage],
] as const;

export function FieldApp() {
  const { session, can, setScope, scope, scopeGeneration, warehouses, owners, signOut } = useSession();
  const { pathname } = useLocation();
  const [online, setOnline] = useState(navigator.onLine);
  useEffect(() => {
    const changed = () => setOnline(navigator.onLine);
    window.addEventListener('online', changed);
    window.addEventListener('offline', changed);
    return () => { window.removeEventListener('online', changed); window.removeEventListener('offline', changed); };
  }, []);
  const allowed = stations.filter(([key]) => {
    const item = NAV_ITEMS.find(i => i.key === key);
    return item && (!item.permission || can(item.permission) || item.anyPermission?.some(can));
  });
  const page = pathname.split('/')[2];
  return <div className="field">
    <header><Link to="/pda"><HomeOutlined /> 现场作业</Link>
      <span>{session?.principal_id}</span>
      <Link to="/">控制台</Link>
      <Button aria-label="退出登录" icon={<LogoutOutlined />} onClick={signOut}/>
    </header>
    <div className="fieldScope">
      <Select showSearch optionFilterProp="label" aria-label="作业仓库" placeholder="选择仓库"
        value={scope.warehouseId ?? undefined} onChange={warehouseId => setScope({ ...scope, warehouseId })}
        options={warehouses.map(w => ({ value: w.id, label: w.code + ' · ' + w.name }))}/>
      <Select showSearch allowClear optionFilterProp="label" aria-label="作业货主" placeholder="全部授权货主"
        value={scope.ownerId ?? undefined} onChange={id => setScope({ ...scope, ownerId: id ?? null })}
        options={owners.map(o => ({ value: o.id, label: o.code + ' · ' + o.name }))}/>
    </div>
    <PendingCommandsBar />
    {!online ? <Alert type="warning" showIcon message="网络已断开，暂停现场操作。恢复连接后先核对待确认命令。"/> :
      <main key={scopeGeneration + ':' + page}>
        {page && <Link className="fieldBack" to="/pda">‹ 返回作业台</Link>}
        <Routes>
          <Route index element={<>
            <h1>今天的作业</h1>
            <div className="fieldMenu">
              {can('task.read') && <Link to="tasks">我的任务</Link>}
              {can('task.read') && can('stock.read') && <Link to="vas">增值作业</Link>}
              {can('stock.read') && <Link to="stock">扫描查库存</Link>}
              {can('stock.read') && <Link to="balances">库存明细 · 异常登记</Link>}
              {allowed.map(([key, label]) => <Link key={key} to={key}>{label}</Link>)}
            </div>
          </>}/>
          {can('task.read') && <Route path="tasks" element={<Queue/>}/>}
          {can('task.read') && can('stock.read') && <Route path="vas" element={<Station name="vas"><Vas/></Station>}/>}
          {can('stock.read') && <Route path="stock" element={<FindStock/>}/>}
          {can('stock.read') && <Route path="balances" element={<InventoryPage/>}/>}
          {allowed.map(([key, , Component]) => <Route key={key} path={key} element={<Station name={key}><Component/></Station>}/>)}
          <Route path="*" element={<Alert type="warning" message="当前岗位无此作业，请返回核对权限。"/>}/>
        </Routes>
      </main>}
  </div>;
}

const guidance:Record<string,[string,string]> = {
  inbound:['入库单号','先核对原单与到货批次，再按实收数量逐行登记。短收须单独申请。'],
  outbound:['出库单号','核对暂存实物，装入正确容器后封箱。复核、装车和发运分别确认。'],
  vas:['增值作业号','核对指令后本人认领。实物不符请报告现场异常。'],
  operations:['移库或调拨单号','核对起点、实扫终点。跨仓到达只确认实际签收量。'],
  counting:['盘点计划号','进入计划后按库位清点，初盘和复盘分别留证。'],
  reverse:['客户退货单号','核对原发运和可退余量。收货先隔离，质检人员另行判定。'],
  production:['生产工单号','核对工单、实物与凭据号。送达和余料退回请扫实际库位。'],
  incidents:['发现单号','记录发现与隔离，等待独立判定。处置后核对实物再结案。'],
};

function Station({name,children}:{name:string;children:React.ReactNode}) {
  const {can}=useSession();
  const [params,change]=useSearchParams();
  const info=guidance[name];
  const search=params.get('search')||'';
  return <>
    {info&&<div className="stationGuide">
      <strong>{info[1]}</strong>
      <Scanner label={'扫描'+info[0]} onCode={value=>change({search:value},{replace:true})}/>
      {search&&<Button onClick={()=>change({},{replace:true})}>清除扫码条件 · {search}</Button>}
    </div>}
    {['putaway','outbound','operations'].includes(name)&&can('task.read')&&
      <Link className="fieldBack" to="/pda/tasks">扫描任务号 · 执行已分派作业 →</Link>}
    <div key={search}>{children}</div>
  </>;
}

function Scanner({ label, onCode }: { label: string; onCode: (code: string) => void }) {
  const [text, setText] = useState('');
  const oversized = text.trim().length > 180;
  const [reads,count]=useState(0);
  const input=useRef<import('antd').InputRef>(null);
  function submit(e: FormEvent) {
    e.preventDefault();
    const code = text.trim();
    if (!code || oversized) return;
    count(n=>n+1);
    onCode(code);
    input.current?.focus();
    setText('');
  }
  return <><form className="fieldScan" onSubmit={submit}>
    <Input ref={input} aria-label={label} prefix={<BarcodeOutlined/>} autoComplete="off" placeholder={label}
      value={text} onChange={e => setText(e.target.value)}/>
    <Button htmlType="submit" type="primary">识别</Button>
  </form>
    {oversized?<Alert type="warning" message="编码超过 180 字符，请核实标签。"/>:
      reads>0&&<div className="scanFeedback" role="status">已读取 {reads} 次 · 请核对业务结果</div>}
  </>;
}

const modes = { hu_code: '容器', location: '库位', product: '物料', serial_no: '序列号', lot_code: '批次' };
type Mode = keyof typeof modes;

function FindStock() {
  const [mode, setMode] = useState<Mode>('hu_code');
  const { token, scope } = useSession();
  const [match, setMatch] = useState<{code:string; field:string; value:string|number; read:number}>();
  const [error, setError] = useState('');
  const [offset, setOffset] = useState(0);
  const seq = useRef(0);
  const stock = useCapabilityRead<ConsolePage<StockRow>>('CAP-WEB-003', !match ? null : {
    warehouse_id: scope.warehouseId, owner_id: scope.ownerId ?? undefined,
    [match.field]: match.value, limit: 10, offset,
  },undefined,match?.read);
  usePageBusinessContext({ module: '现场库存', warehouseId: scope.warehouseId, ownerId: scope.ownerId,
    row: match && { kind: mode, label: match.code } });
  async function search(code:string) {
    const seqNow = ++seq.current;
    setError(''); setMatch(undefined); setOffset(0);
    if (!scope.warehouseId) return setError('请先选择作业仓库。');
    try {
      if (mode === 'location' || mode === 'product') {
        const exact = await loadPicker(token, mode, { ...scope, scan: code, limit: 2 });
        if (seqNow !== seq.current) return;
        if (!exact[0] || exact.length !== 1) return setError('无法唯一定位，请检查完整编码和货主。');
        setMatch({read:seqNow, code:exact[0].code, field: mode + '_id', value: exact[0].id });
      } else setMatch({read:seqNow,code, field: mode, value: code});
    } catch (e) { if (seqNow === seq.current) setError(describeError(e)); }
  }
  return <>
    <h1>扫描查库存</h1>
    <Select aria-label="条码类型" value={mode} onChange={v => { seq.current++; setMode(v); setMatch(undefined); setError(''); }}
      options={Object.entries(modes).map(([value,label]) => ({value,label}))}/>
    <Scanner key={mode} label={'扫描或输入' + modes[mode] + '编码'} onCode={search}/>
    {error && <Alert type="warning" message={error}/>}
    {match && <>
      <Button className="currentScan" icon={<SyncOutlined/>} onClick={stock.reload}>{match.code} · 刷新</Button>
      {stock.loading ? <p>正在核对实存…</p> : stock.error ? <Alert type="warning" message={stock.error}/> :
      stock.data && <>
        {!stock.data.total && <Empty description="当前授权范围未查到库存"/>}
        {stock.data.rows.map(r => <article key={r.location_id + ':' + r.identity_id}>
          <b>{r.sku} · {r.product_name}</b>
          <p>{r.location_code} · {r.owner_code} · {r.hu_code || '散件'}</p>
          <p>{[r.lot_code, r.serial_no].filter(Boolean).join(' · ')}</p>
          <div>在库 {r.on_hand} {r.uom} · 可分配 {r.allocatable} {r.uom}</div>
          <small>预占 {r.reserved} · 冻结 {r.held} · {r.allocatable_reason}</small>
        </article>)}
        <Pagination simple hideOnSinglePage current={offset/10+1} total={stock.data.total} pageSize={10}
          onChange={v => setOffset((v-1)*10)}/>
      </>}
    </>}
  </>;
}

function Queue() {
  const { scope, session } = useSession();
  const [mine, setMine] = useState(true);
  const [offset, setOffset] = useState(0);
  const [search, setSearch] = useState('');
  const tasks = useCapabilityRead<ConsolePage<TaskRow>>('CAP-WEB-004', !scope.warehouseId ? null : {
    warehouse_id: scope.warehouseId, owner_id: scope.ownerId ?? undefined,
    assigned_to: mine ? session?.principal_id : undefined, open_only: true,
    search: search || undefined, offset, limit: 10,
  });
  const {reload} = tasks;
  useEffect(() => {
    const refresh = () => void reload();
    window.addEventListener('ffwms:reload', refresh);
    return () => window.removeEventListener('ffwms:reload', refresh);
  }, [reload]);
  return <>
    <h1>现场任务</h1>
    <Button type={mine?'primary':'default'} onClick={() => { setMine(true); setOffset(0); }}>分派给我</Button>
    <Button type={!mine?'primary':'default'} onClick={() => { setMine(false); setOffset(0); }}>授权队列</Button>
    <Button aria-label="刷新队列" icon={<SyncOutlined/>} onClick={tasks.reload}/>
    <Scanner label="扫描任务号" onCode={s => { if(s===search&&!offset)void reload();setSearch(s); setOffset(0); }}/>
    {search && <Button onClick={() => {setSearch('');setOffset(0);}}>清除筛选 · {search}</Button>}
    {!scope.warehouseId ? <p>请先选择仓库。</p> : tasks.loading ? <p>正在读取任务…</p> :
      tasks.error ? <Alert type="error" message={tasks.error}/> : tasks.data && <>
        {!tasks.data.total && <Empty description="没有匹配的待办任务"/>}
        {tasks.data.rows.map(task => <article key={task.id}>
          <Tag color="blue">{stateLabel(task.state)}</Tag> {kindLabel(task.kind)}
          <h2>{task.task_no}</h2>
          <p>{task.assigned_to || '待分派'} · 已确认 {task.confirmed_lines}/{task.line_count} 行</p>
          {task.kind === 'vas' ? <Link to={'/pda/vas?search='+encodeURIComponent(task.task_no)}>核对增值作业</Link> : <>
          {task.lines.map(line => <FieldLine key={line.line_no} task={task} line={line} reload={tasks.reload}/>)}
          <TaskOperations task={task} onChanged={tasks.reload}/></>}
        </article>)}
        <Pagination simple hideOnSinglePage current={offset/10+1} total={tasks.data.total} pageSize={10}
          onChange={v => setOffset((v-1)*10)}/>
      </>}
  </>;
}

function FieldLine({ task, line, reload }: {task:TaskRow;line:TaskRow['lines'][number];reload:()=>void}) {
  const { can, token, scope } = useSession();
  const [scan, setScan] = useState('');
  const [reason, setReason] = useState('');
  const [qty, setQty] = useState('');
  const [busy, setBusy] = useState(false);
  const gate = useRef(false);
  const write = useSubmission();
  const pick = task.kind === 'pick';
  const target = line.suggested_code || line.to_code;
  const serial = pick && line.serial_required;
  const barcode = pick ? line.hu_code || line.sku : target || '现场选位';
  const actionable = barcode && can('task.execute') && (!pick || can('task.post'))
    && ['assigned','in_progress'].includes(task.state)
    && !['posted','confirmed','cancelled'].includes(line.state);
  async function confirm() {
    if (gate.current || !scan || (pick && !serial && scan !== barcode) || !qty) return;
    gate.current = true; setBusy(true); setReason('');
    try {
      const payload: Record<string,unknown> = { task_id: task.id, line_no: line.line_no, qty,
        evidence: [{kind:'scan',value:scan}] };
      if (!pick) {
        const exact = await loadPicker(token, 'location', {warehouseId:scope.warehouseId,scan,limit:2});
        if (!exact[0] || exact.length !== 1) return setReason('请核对唯一的实际目标位。');
        payload.to_location_id = exact[0].id;
      }
      const outcome = await write.write(pick?'CAP-OUT-004':'CAP-TASK-010', payload);
      if (outcome.kind === 'done') reload();
      else setReason(outcome.record.message || '提交尚未确认，请查询原命令。');
    } catch (e) {setReason(describeError(e));}
    finally { gate.current = false; setBusy(false); }
  }
  return <section>
    <b>{line.sku} · {line.qty} {line.uom}</b> · {stateLabel(line.state)}
    <p>{[line.hu_code, line.lot_code, line.serial_no].filter(Boolean).join(' · ')}</p>
    <p>{line.from_code || '来源待核'} → {target || '现场选位'}</p>
    {actionable && <>
      <Scanner label={serial ? '扫描实物序列号' : pick ? '扫描实物编码' : '扫描目标库位'} onCode={code => {
        setScan(!pick || serial || code === barcode ? code : '');setReason(!pick || serial || code === barcode ? '' : '条码与本行不符，请重新核对。');
      }}/>
      {scan && <p>{!pick ? '提交时核对库位' : serial ? '提交时核对序列号' : '已核对'} {scan}</p>}
      <Input aria-label="实际数量" placeholder="实际数量" value={qty} inputMode="decimal" onChange={e => setQty(e.target.value)}/>
      <Button type="primary" block disabled={!qty || !scan || write.last?.state === 'unknown'} loading={busy} onClick={confirm}>
        {pick?'确认本行拣货':'确认本行实作'}
      </Button>
      {reason && <Alert message={reason} type="warning"/>}
    </>}
  </section>;
}
