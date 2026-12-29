import {Alert,Button,Card,Checkbox,Collapse,Input,InputNumber,List,Popconfirm,Select,Space,Tag,Typography} from 'antd';
import {useEffect,useRef,useState} from 'react';
import {useSession} from '../../../app/session-context';
import {invokeRead} from '../../../api/commands';
import {describeError} from '../../../api/errors';
import {useSubmission} from '../../../api/submission';
import {useCapabilityRead} from '../../../components/console/useCapabilityRead';
import {saveFile,type Spec} from './definition';

type Edition={author:string;title:string;revision_id:number;version:number;shared:boolean;days:number;design:Spec;archived:boolean;at:string};
type Run={run_id:number;revision_id:number;format:'csv'|'xlsx';at:string;total:number;worker?:string;sha256:string};
type Scope={warehouse_id:number;owner_id:number;topic:string};
type Page<T>={rows:T[];more:boolean};
type Attempt={version:number;actor:string;at:string;outcome:string;evidence:{code?:string;missed?:number}};
type Job={version:number;state?:string;due:string;minutes:number;worker:string;format:string;digest?:string};
type Envelope<T>={data:T};
const readKey='CAP-RPT-024';
const writeKey='CAP-RPT-025';
const states:Record<string,string>={paused:'已停止',retry:'等待重试',attention:'待核实',active:'已启用',generated:'生成成功',publish:'发布',pause:'停止',resume:'恢复'};
const fileOptions=[{label:'Excel',value:'xlsx'},{label:'CSV',value:'csv'}];
const date=(s:string)=>new Date(s).toLocaleString();
type Command=(fields:Record<string,unknown>)=>Promise<void>;

function Pager({page,step,more}:{page:number;step:(value:number)=>void;more?:boolean}){
  return page||more?<Space><Button disabled={!page} onClick={()=>step(page-1)}>上一页</Button>
    <Typography.Text>第 {page+1} 页</Typography.Text><Button disabled={!more} onClick={()=>step(page+1)}>下一页</Button></Space>:null;
}

export function Library({base,spec,load}:{base:Scope;spec:Spec;load:(value:Spec,days:number)=>void}){
  const {can,canAll,session,token}=useSession();
  const {write}=useSubmission();
  const [mode,tab]=useState('library');
  const [page,step]=useState(0);
  const [refresh,reload]=useState(0);
  const [title,name]=useState('');
  const [days,windowSize]=useState(30);
  const [share,publish]=useState(false);
  const [edition,activate]=useState<Edition>();
  const [error,fail]=useState('');
  const [busy,wait]=useState(false);
  const [notice,notify]=useState('');
  const active=useRef(false);
  useEffect(()=>{active.current=true;return()=>{active.current=false}},[]);
  const designer=can('report.design');
  const own=edition?.author===session?.principal_id;
  const same=own&&edition&&edition.title===title.trim();
  const edit=canAll(['report.design','schedule.read','schedule.manage'])&&base.topic!=='review';
  const book=useCapabilityRead<Envelope<Page<Edition&Run>>>(readKey,{...base,action:mode,offset:page*30});
  const list=book.data?.data;
  async function submit(fields:Record<string,unknown>){
    if(busy)return;
    wait(true);fail('');notify('');
    try{
      const result=await write(writeKey,{...base,...fields});
      if(!active.current)return;
      if(result.kind==='done'){
        if(fields.action==='save'){
          activate(undefined);name('');publish(false);
          tab('library');step(0);
        }
        if(fields.action==='generate'){tab('runs');step(0)}
        notify(fields.action==='save'?'已保存新版本，请从列表选用。':fields.action==='generate'?'已生成，文件仅本人可见。':'排程已更新。');
        reload(v=>v+1);void book.reload();
      }else fail(result.kind==='refused'?describeError(result.error):'本次结果尚待核实，请先查看提交记录。');
    }catch(e){fail(describeError(e))}finally{wait(false)}
  }
  function select(r:Edition){
    activate(r);fail('');notify('');
    const myself=r.author===session?.principal_id;
    name(myself?r.title:'');publish(myself&&r.shared&&can('report.publish'));windowSize(r.days);load(r.design,r.days);
  }
  async function download(row:Run){
    if(!token||busy)return;
    wait(true);fail('');
    try{
      const response=await invokeRead<Envelope<{file:string}>>(token,readKey,{...base,action:'download',run_id:row.run_id});
      if(active.current)saveFile('报表-'+row.at.slice(0,10),row.format,response.result.data.file);
    }catch(e){fail(describeError(e))}finally{wait(false)}
  }
  function save(archived=false){
    return submit({action:'save',design:spec,version:same?edition!.version:0,title,days,shared:!archived&&share,archived});
  }
  return <Collapse items={[{key:'books',label:'个人与共享模板 · 运行历史',children:<Space direction="vertical" size={12} style={{width:'100%'}}>
    {designer&&<Space wrap>
      <Input value={title} placeholder="模板名称" maxLength={80} onChange={e=>name(e.target.value)}/>
      {base.topic!=='balance'&&<span>默认最近 <InputNumber aria-label="滚动天数" value={days} onChange={n=>windowSize(n??30)} precision={0} min={1} max={3660}/> 天</span>}
      {can('report.publish')&&<Checkbox checked={share} onChange={e=>publish(e.target.checked)}>同仓同货主共享定义</Checkbox>}
      <Button disabled={busy||!title.trim()||!spec.columns.length} onClick={()=>save()}>{same?'保存下一版本':'保存为模板'}</Button>
      {same&&!edition?.archived&&<Popconfirm title="归档后将撤回当前共享，保留所有历史记录。" onConfirm={()=>save(true)}><Button disabled={busy}>归档</Button></Popconfirm>}
    </Space>}
    {error&&<Alert type="error" message={error}/>}
    {notice&&<Alert type="success" message={notice}/>}
    <Space wrap>{Object.entries({library:'可用模板',...(designer?{versions:'我的版本',runs:'我的文件'}:{})}).map(([k,v])=>
      <Button key={k} disabled={busy} type={mode===k?'primary':'default'} onClick={()=>{step(0);tab(k)}}>{v}</Button>)}
      <Button onClick={()=>{void book.reload();reload(v=>v+1)}}>刷新记录</Button>
      <Pager page={page} step={step} more={list?.more}/>
    </Space>
    {book.error&&<Alert type="error" message={book.error}/>}
    {!book.loading&&list&&<List size="small" dataSource={list.rows} locale={{emptyText:'本主题暂无记录'}} renderItem={r=>
      <List.Item>{mode==='runs'?<Space wrap><span>{date(r.at)} · {r.worker??'本人'} · {r.total} 行</span>
        <Typography.Text type="secondary" copyable={{text:r.sha256}}>校验值 {r.sha256.slice(0,12)}…</Typography.Text>
        <Button disabled={busy} onClick={()=>download(r)}>下载 {r.format.toUpperCase()}</Button></Space>:
        <Space wrap><Tag>{r.archived?'已归档':r.shared?'共享':'个人'}</Tag><b>{r.title}</b>
          <span>第 {r.version} 版 · {r.author} · {date(r.at)}</span>
          <Button disabled={busy} onClick={()=>select(r)}>载入定义</Button>
          {designer&&mode==='library'&&fileOptions.map(f=><Button key={f.value} disabled={busy}
             onClick={()=>submit({action:'generate',format:f.value,revision_id:r.revision_id})}>按此版生成 {f.label}</Button>)}
        </Space>}</List.Item>}/>}
    {edition&&<Typography.Text>已载入 {edition.title} 第 {edition.version} 版。生成和排程使用保存的筛选与滚动区间，临时修改请先保存。</Typography.Text>}
    {edit&&edition&&own&&!edition.archived&&<Schedule key={edition.revision_id+'-'+refresh} target={{...base,revision_id:edition.revision_id}}
      busy={busy} submit={submit}/>}
  </Space>}]}/>;
}

function Schedule({target,busy,submit}:{target:Scope&{revision_id:number};busy:boolean;submit:Command}){
  const {token}=useSession();
  const [person,choose]=useState<number>();
  const [page,step]=useState(0);
  const [history,move]=useState(0);
  const [minutes,setMinutes]=useState(0);
  const [format,setFormat]=useState('xlsx');
  const [reason,explain]=useState('');
  const [proof,show]=useState<{plan:string;digest:string;worker:string}>();
  const [error,fail]=useState('');
  const job=useCapabilityRead<Envelope<Job>>(readKey,{...target,action:'schedule'});
  const attempts=useCapabilityRead<Envelope<Page<Attempt>>>(readKey,{...target,action:'attempts',offset:history*30});
  const workers=useCapabilityRead<Envelope<Page<{worker_id:number;label:string}>>>(readKey,
    {warehouse_id:target.warehouse_id,owner_id:target.owner_id,topic:target.topic,action:'workers',offset:page*30});
  const info=job.data?.data;
  if(!info)return job.error?<Alert type="warning" message={job.error}/>:null;
  const ticket={...target,version:info.version};
  const plan={...ticket,worker_id:person,minutes,format};
  const signature=JSON.stringify(plan);
  async function preview(){
    if(!token)return;
    fail('');show(undefined);
    try{
      const reply=await invokeRead<Envelope<Job>>(token,readKey,{...plan,action:'preview'});
      const result=reply.result.data;
      show({plan:signature,digest:result.digest!,worker:result.worker});
    }catch(e){fail(describeError(e))}
  }
  return <Card size="small" title="受控后台生成">
    {info.state&&<p>{states[info.state]} · {info.worker} · {info.minutes?'每 '+info.minutes+' 分钟':'单次'} · {info.format.toUpperCase()}
      {info.state==='active'&&' · 下次 '+date(info.due)}</p>}
    {[workers.error,attempts.error,error].map((msg,i)=>msg?<Alert key={i} message={msg} type="error"/>:null)}
    <Space wrap>
      <Select aria-label="报表值守服务" style={{width:185}} value={person} placeholder="选择值守服务" loading={workers.loading}
        options={workers.data?.data.rows.map(r=>({value:r.worker_id,label:r.label}))} onChange={choose}/>
      <Pager step={n=>{choose(undefined);step(n)}} page={page} more={workers.data?.data.more}/>
      <span>每 <InputNumber aria-label="周期分钟数" min={0} max={10080} precision={0} value={minutes} onChange={n=>setMinutes(n??0)}/> 分钟，0 表示一次</span>
      <Select value={format} options={fileOptions} onChange={setFormat} aria-label="生成格式"/>
      <Input placeholder="排程操作原因" value={reason} maxLength={160} onChange={e=>explain(e.target.value)}/>
      <Button disabled={!person||busy} onClick={preview}>预演排程</Button>
      {info.state&&<Button disabled={busy||!reason.trim()} onClick={()=>submit({...ticket,reason,action:info.state==='active'||info.state==='retry'?'pause':'resume'})}>
        {info.state==='active'||info.state==='retry'?'停止计划':'恢复计划'}</Button>}
    </Space>
    {proof&&proof.plan===signature&&<Alert type="info" message={proof.worker+' · '+(minutes?'立即到期，此后每 '+minutes+' 分钟':'仅生成一次')+' · '+format.toUpperCase()+' · 仅本人可下载'}
      action={<Button disabled={busy||!reason.trim()} onClick={()=>submit({...plan,reason,action:'publish',digest:proof.digest})}>确认发布排程</Button>}/>}
    {attempts.data?.data.rows.map(r=><p key={r.version}>{date(r.at)} · {r.actor} · {states[r.outcome]??'待核实'}
      {r.evidence.code?' · 请检查数据集、服务权限或模板后重新预演':''}{r.evidence.missed?' · 跳过 '+r.evidence.missed+' 轮':''}</p>)}
    <Pager page={history} step={move} more={attempts.data?.data.more}/>
  </Card>;
}
