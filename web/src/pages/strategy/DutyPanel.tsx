import { useState } from 'react';
import { Alert, Button, Card, Input, InputNumber, Select, Space, Switch, Table, Tag } from 'antd';
import { topics } from '../dashboard/riskCatalog';
import { useSession } from '../../app/session-context';
import { OperationForm } from '../../components/console/OperationForm';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';

type Site={warehouse_id:number;owner_id:number;kind:string};
type Source={source_id:number;version:number;label:string;minimum:string;level:string;uom:string};
type Worker={worker_id:number;label:string};
type Policy=Site & {worker_id:number;source_id:number;version:number;minutes:number;dispatch:boolean};
type Row={source:Source;worker:string;schedule_id:number;version:number;state:string;due:string;minutes:number;dispatch:boolean};
type Run={actor:string;version:number;time:string;outcome:string;evidence:{scan?:{matches:number;created:number};reason?:string;missed?:number;task?:{task_no:string};evaluation?:{suggested_qty:string;reasons:string[]}}};
const labels:Record<string,string>={scanned:'已巡检',active:'运行',paused:'已暂停',retry:'等待重试',attention:'需接管',published:'已发布',pause:'暂停',resume:'立即补跑',dispatched:'已派工',evaluated:'已评估',
  already_covered_by_open_tasks:'在办任务已覆盖',above_min_level:'未低于下限',target_location_full:'目标位已满',no_legal_quantity:'无可搬数量'};
const mode=(v:boolean,site:Site)=>site.kind.startsWith('risk.')?'巡检并通知责任人':v?'按建议自动下达任务':'仅评估';
const when=(s:string)=>new Date(s).toLocaleString('zh-CN');
const reason=[{name:'reason',label:'操作依据',rules:[{required:true,message:'请补充依据'}],render:()=> <Input maxLength={160}/>}];
function useRows<T>(site:Site,action:string,extra:Record<string,unknown>={}) {
  const [offset,set]=useState(0);
  const q=useCapabilityRead<{data:{rows:T[];more:boolean}}>('CAP-SCH-001',{...site,action,offset,...extra});
  const nav=<Space>{q.error && <Alert type="error" message={q.error}/>}
    {(offset>0 || q.data?.data.more) && <>
      <Button disabled={q.loading || !offset} onClick={()=>set(offset-30)}>上页</Button>
      <Button disabled={q.loading || !q.data?.data.more} onClick={()=>set(offset+30)}>下页</Button></>}</Space>;
  return {rows:q.data?.data.rows||[],nav,reload:q.reload,loading:q.loading};
}

export function DutyPanel(){
  const {can,canAll,scope}=useSession();
  const [selected,change]=useState<string>();
  if(!can('schedule.read'))return <Alert message="需要值守查看岗位。"/>;
  if(!scope.warehouseId||!scope.ownerId)return <Alert message="请先选择仓库与货主。"/>;
  const kinds=[
    ...(canAll(['task.read','task.write','stock.read'])?[{value:'replenish',label:'补货值守'}]:[]),
    ...topics.filter(t=>canAll(['alert.read','alert.scan',...t.permissions])).map(t=>({value:'risk.'+t.value,label:'巡检 · '+t.label}))];
  const kind=kinds.find(k=>k.value===selected)?.value||kinds[0]?.value;
  if(!kind)return <Alert message="还需要来源业务授权。"/>;
  return <>
    {kinds.length>1&&<Select style={{width:260,marginBottom:12}} aria-label="值守类型" options={kinds} value={kind} onChange={change}/>}
    <Board key={kind} site={{warehouse_id:scope.warehouseId,owner_id:scope.ownerId,kind}}
      manage={can('schedule.manage')&&can(kind==='replenish'?'strategy.manage':'alert.configure')}/>
  </>;
}

function Board({site,manage}:{site:Site;manage:boolean}){
  const [generation,reload]=useState(0);
  const list=useRows<Row>(site,'list');
  const refresh=()=>{list.reload();reload(x=>x+1);};
  return <Space direction="vertical" style={{width:'100%'}}>
    <Alert message={site.kind==='replenish'?'补货值守只安排任务，现场岗位核实移交后才改变库存。到期未执行请核查服务进程、授权和策略。':
    '巡检复用已发布的预警规则。请在工作台核实风险，到原业务入口处理，再复查解除。'}/>
    {manage&&<Editor key={generation} site={site} refresh={refresh}/>}
    <Card size="small" title="值守排程" extra={<Button onClick={refresh}>刷新排程</Button>}>
      <Table<Row> loading={list.loading} rowKey="schedule_id" dataSource={list.rows} pagination={false} scroll={{x:760}}
        expandable={{expandedRowRender:r=><History key={r.schedule_id+'-'+r.version} site={site} row={r}/>}}
        columns={[
          {title:'来源',render:(_,r)=>r.source.label},
          {title:'责任服务',dataIndex:'worker'},
          {title:'安排',render:(_,r)=>mode(r.dispatch,site)+' · 每 '+r.minutes+' 分钟'},
          {title:'状态与到期时间',render:(_,r)=><><Tag color={r.state==='attention'?'red':'blue'}>{labels[r.state]}</Tag>
            {['retry','active'].includes(r.state)&&<span>{when(r.due)} {Date.parse(r.due)<Date.now()?'待执行':''}</span>}</>},
          {title:'接管',render:(_,r)=>manage&&<Space>{(r.state==='paused'?['resume']:['pause','resume']).map(action=>
            <OperationForm key={action+r.version} buttonLabel={labels[action]+'值守'} title={labels[action]+'值守'} capabilityId="CAP-SCH-002" fields={reason}
              description={r.source.label+' · '+mode(r.dispatch,site)+'。不撤销已下达任务。'}
              base={{...site,action,schedule_id:r.schedule_id,version:r.version}} onDone={refresh}/>)}</Space>},
        ]}/>
      {list.nav}
    </Card>
  </Space>;
}

function Editor({site,refresh}:{site:Site;refresh:()=>void}){
  const choices=useRows<Source>(site,'sources');
  const workers=useRows<Worker>(site,'workers');
  const [id,pick]=useState<number>();
  const [worker,assign]=useState<number>();
  const [minutes,interval]=useState<number|null>(60);
  const [dispatch,auto]=useState(false);
  const source=choices.rows.find(x=>x.source_id===id);
  const plan=source && worker && minutes && workers.rows.some(x=>x.worker_id===worker)
    ? {...site,worker_id:worker,source_id:source.source_id,minutes,dispatch,version:source.version}:null;
  return <Card size="small" title={site.kind==="replenish"?"发布或变更补货值守":"发布或变更风险巡检"}>
    <Space wrap>
      <Select style={{minWidth:240}} placeholder={site.kind==="replenish"?"选择补货策略":"选择已发布规则"} value={source?.source_id} onChange={pick}
        options={choices.rows.map(x=>({value:x.source_id,label:x.label}))}/>{choices.nav}
      <Select style={{minWidth:170}} placeholder="选择值守服务" value={workers.rows.find(x=>x.worker_id===worker)?.worker_id} onChange={assign}
        options={workers.rows.map(x=>({value:x.worker_id,label:x.label}))}/>{workers.nav}
      <label>间隔（分） <InputNumber min={1} max={10080} precision={0} value={minutes} onChange={interval}/></label>
      {site.kind==='replenish'&&<Switch checked={dispatch} onChange={auto} checkedChildren="受控派工" unCheckedChildren="仅评估"/>}
    </Space>
    {plan&&<Preview key={JSON.stringify(plan)} plan={plan} refresh={refresh}/>}
  </Card>;
}

function Preview({plan,refresh}:{plan:Policy;refresh:()=>void}){
  const q=useCapabilityRead<{data:{source:Source;digest:string;worker:string}}>('CAP-SCH-001',{...plan,action:'preview'});
  const v=q.data?.data;
  if(!v)return q.error?<Alert type="error" message={q.error}/>:<p>正在核对…</p>;
  const note=v.source.label+(plan.kind==='replenish'?' · 下限 '+v.source.minimum+'，目标 '+v.source.level+' '+v.source.uom:'')+' · '+v.worker+
    ' 每 '+plan.minutes+' 分钟'+mode(plan.dispatch,plan)+'。'+(plan.version?'替换已有排程。':'')+'发布后立即到期。';
  return <><p>{note}</p><OperationForm buttonLabel="发布值守" title="发布值守" description={note} fields={reason}
    capabilityId="CAP-SCH-002" base={{...plan,action:'publish',digest:v.digest}} onDone={refresh}/></>;
}

function History({site,row}:{site:Site;row:Row}){
  const log=useRows<Run>(site,'history',{schedule_id:row.schedule_id});
  return <>{log.rows.map(r=>{
    const e=r.evidence;
    return <p key={r.version}>{when(r.time)} · {r.actor} · {labels[r.outcome]} {e.reason}
      {e.scan&&' 匹配 '+e.scan.matches+'，新增 '+e.scan.created}
      {e.evaluation&&' 建议 '+e.evaluation.suggested_qty+' '+row.source.uom+' '+e.evaluation.reasons.map(x=>labels[x]||'请核实来源与容量').join('、')}
      {e.task&&' 任务 '+e.task.task_no}{!!e.missed&&' 合并漏检 '+e.missed+' 次'}
      {r.outcome==='attention'&&' 请核实授权、来源和现场条件后补跑或重新发布。'}</p>;
  })}{log.nav}</>;
}
