import { stateLabel } from '../components/StatusTag';
import { Management } from './Management';
import { AnalysisText } from './AnalysisText';
import { links } from './links';
import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { Button, Input, Alert, Tag, Empty, Tooltip, Select } from 'antd';
import { ArrowsAltOutlined, ShrinkOutlined, MinusOutlined, SendOutlined, PlusOutlined, EditOutlined, RobotOutlined, ReloadOutlined } from '@ant-design/icons';
import { useSession } from '../app/session-context';
import { request, readProgress } from '../api/http';
import { currentPageContext } from './page-context';
import { Handbook } from './Handbook';
import './assistant.css';
import { businessValue, names } from './language';
import { useCapabilityRead } from '../components/console/useCapabilityRead';

const api = '/v1/copilot';
const labels = { running:'处理中', waiting_confirmation:'待本人确认', waiting_approval:'等待独立审批',
  unknown:'业务结果待查', stopped:'已停止', failed:'未完成', succeeded:'本轮分析结束' };
type RefData = Record<string,unknown>;
interface Entry {title?:string;ref?:string;has_receipt?:boolean;kind:string; message:string; key?:string; payload?:RefData; result?:RefData; approval?:string}
interface Job {
  steps?:Step[];
  id:string; goal:string; state:keyof typeof labels; revision:number; draft:string; events:Entry[];
  pending?:{key:string; payload:RefData; mode:string; approval?:string}; page:RefData;
}
interface History { jobs:Job[]; more:boolean }
interface Thread {id:string; title:string}
const active = (j:Job) => ['running','unknown','waiting_confirmation','waiting_approval'].includes(j.state);
const terms:Record<string,string> = {
  ...names,
  'CAP-KB-001':'产品资料 · 仅供参考',source:'来源',category:'分类',body:'内容',title:'标题',edition:'适用版本',release:'修订号',
  'CAP-MD-012':'新增仓库基础资料','CAP-MD-013':'新增物料','CAP-IN-006':'创建入库单',
  'CAP-OUT-001':'创建出库单','CAP-OUT-002':'分配出库需求','CAP-WEB-014':'生成拣货任务',
  'CAP-RET-004':'申请报废（不直接过账）','CAP-CNT-001':'发起盘点并冻结范围',
  'CAP-WEB-003':'库存查询','CAP-WEB-004':'现场任务',
  from_step:'引用步骤',path:'回执字段',id:'标识',owner:'货主',zone:'库区',location:'库位',assignee:'执行人',kind:'类型',
  orders:'入库单',receipts:'收货单',receipt_no:'收货单号',summary:'说明',product_name:'物料名称',
  expected_qty_text:'计划',received_qty:'已收',shipped_qty:'已发',accepted_qty:'接收数量',
  'CAP-WEB-001':'入库查询','CAP-WEB-002':'出库查询',
  action:'操作',create:'新增',code:'编码',entity:'资料类型',name:'名称',warehouse:'仓库',warehouse_id:'仓库',
  owner_id:'货主',product_id:'物料',zone_id:'库区',sku:'物料编码',qty:'数量',expected_qty:'预计数量',
  lot_code:'批次',serial_no:'序列',uom:'单位',location_code:'库位',order_no:'单号',order_id:'订单',
  on_hand:'在库',allocatable:'可分配',reserved:'预占',held:'冻结',count:'本次',total:'共计',
  owner_code:'货主',warehouse_code:'仓库',quality_status:'质量状态',state:'状态',status:'状态',
  plan_no:'盘点单号',locations:'库位',lines:'明细',rows:'记录',post:'过账',dispatch:'下达',
  staging_location_id:'暂存位',task_no:'任务单号',reason:'原因',doc_no:'单号',note:'说明',
};

export function assistantText(text:string){
  return text.replace(/\bCAP[-_][A-Z]+[-_]\d{3}\b/gi,
    key=>terms[key.toUpperCase().replaceAll('_','-')]??'业务工具')
    .replace(/\*\*([^*]+)\*\*/g,'$1').replace(/`([^`\n]+)`/g,'$1')
    .replace(/^\s*[*-]\s+/gm,'• ');
}

function Facts({data,full=false,field=""}:{data:unknown;full?:boolean;field?:string}):React.ReactNode {
  const {warehouses,owners} = useSession();
  if (Array.isArray(data)) return data.map((obj,i)=><section key={i}><Facts data={obj} full={full} field={field}/></section>);
  if (!data || typeof data!=='object') return <>{businessValue(field,data)}</>;
  return <dl>{Object.entries(data).map(([k,v])=>{
    if (['command_ref','impact_digest','digest'].includes(k) || (!full && (!Object.hasOwn(terms,k) || v==null))) return null;
    const label = (k==='warehouse_id'?warehouses:k==='owner_id'?owners:[]).find(w=>w.id===v)?.name;
    if ((k==='state'||k==='status')&&typeof v==='string') return <div key={k}><dt>{terms[k]}</dt><dd>{stateLabel(v)}</dd></div>;
    return <div key={k}><dt>{Object.hasOwn(terms,k)?terms[k]:'补充参数（请核对详情）'}</dt><dd>{label?label+'（'+String(v)+'）':<Facts data={v} full={full} field={k}/>}</dd></div>;
  })}</dl>;
}

function Parameters({data,capability}:{data:RefData;capability:string}){
  return <>
    <Facts data={data} full/>
    <details><summary>技术详情</summary><code>{capability}</code>
      <pre>{JSON.stringify(data,null,2)}</pre>
    </details>
  </>;
}

interface Step {
  number:number; key:string; title:string; payload:RefData; status?:Job['state']|'pending';
  mode:'proposal'|'query'|'approval'; wait_for?:string;
}
interface Review {id:string; agent:string; goal:string; revision:number; digest:string; steps:Step[]}

function Steps({steps}:{steps:Step[]}) {
  const done=steps.filter(s=>s.status==='succeeded').length;
  return <div className="proposal">
    <strong>计划回执 {done} / {steps.length}</strong>
    <p>顺序执行，后一步以先前回执为准。确认只对以下参数有效。中止不撤销已办理业务。</p>
    {steps.map(s=><details key={s.number} open={s.status!=='succeeded'}>
      <summary>第 {s.number} 步 · {terms[s.key]??(/[一-鿿]/.test(s.title)?s.title:'核对业务步骤')} · {!s.status||s.status==='pending'?'未执行':s.status==='succeeded'?'有回执':labels[s.status]}</summary>
      {s.mode==='approval'&&<Tag color="gold">需独立审批</Tag>}
      {s.wait_for&&<Tag color="blue">{s.wait_for==='posted_task'?'等待现场过账':'等待实际发运'}</Tag>}
      <Parameters data={s.payload} capability={s.key}/>
    </details>)}
  </div>;
}

function Receipt({id,event}:{id:string;event:Entry}) {
  const {token}=useSession();
  const [data,setData]=useState<RefData>();
  const [error,setError]=useState('');
  const [loading,setLoading]=useState(false);
  const rows=Array.isArray(event.result?.rows);
  const path=api+'/jobs/'+id+'/receipts/'+event.ref;
  const size=10;
  const offset=Number(data?.offset??0);
  async function load(start:number) {
    setLoading(true);setError('');
    try {
      const res=await request<RefData>(path+(rows?'?section=rows&limit='+size+'&offset='+start:''),{token,method:'GET'});
      setData(res.data);
    } catch {setData(undefined);setError('回执读取失败，请刷新并核对当前授权。');}
    finally {setLoading(false);}
  }
  return <>
    {error&&<Alert message={error} type="error"/>}
    {!data?<Button loading={loading} onClick={()=>void load(0)}>查看原始回执</Button>:<>
      <Button onClick={()=>setData(undefined)} disabled={loading}>收起回执</Button>
      {rows&&<>
        <p>本次回执 {String(data.total)} 行，查询范围共 {String(event.result?.total??'未知')} 行</p>
        <Button disabled={loading||!offset} onClick={()=>void load(offset-size)}>上一页</Button>
        <Button disabled={loading||offset+size>=Number(data.total)} onClick={()=>void load(offset+size)}>下一页</Button>
        <Facts data={Object.fromEntries(Object.entries(event.result??{}).filter(([k])=>k!=='rows'))}/>
      </>}
      <Facts data={rows?data.rows:data.result} full/>
    </>}
  </>;
}

export function Assistant(){
  const {session,token,scope,can,scopeGeneration,warehouses,owners,setScope} = useSession();
  const location=useLocation();
  const [template,setTemplate]=useState('');
  const [reviews,setReviews]=useState<Review[]>([]);
  const [mode,setMode]=useState<'mini'|'panel'|'full'>('mini');
  const [width,setWidth]=useState(436);
  const [threads,setThreads]=useState<Thread[]>([]);
  const [key,setKey]=useState('');
  const [jobs,setJobs]=useState<Job[]>([]);
  const [more,setMore]=useState(false);
  const [text,setText]=useState('');
  const [title,setTitle]=useState<string|null>(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [reload,setReload]=useState(0);
  const fence=useRef(false);
  const log=useRef<React.ElementRef<"div">>(null);
  const bottom=useRef(true);
  const threadPath=api+'/threads';
  const pref='ffwms.assistant.'+session?.principal_id;
  const refresh=()=>setReload(n=>n+1);
  useEffect(()=>{
    if(mode!=='panel')return;
    const style=document.documentElement.style;
    style.setProperty('--assistant-width',width+'px');
    return ()=>{style.removeProperty('--assistant-width');};
  },[mode,width]);
  const opened=mode!=='mini';
  const model=useCapabilityRead<{available:boolean;unconfigured?:boolean;reason?:string;remote?:boolean;model?:string;connection?:string;sharing?:string;consent?:string}>(
    'CAP-AIM-004',opened&&can('copilot.use')?{}:null);
  const info=model.data;
  const [approved,accept]=useState('');
  const fingerprint=JSON.stringify([session?.principal_id,scopeGeneration,key,location.pathname,template,text,info?.consent]);
  const localGuide=!template&&text.trim().length<=160&&/^(请问)?(如何|怎么|怎样|什么是|为什么要|查手册|查规则|请解释|操作指南)/.test(text.trim());
  const ready=can('copilot.use')&&(localGuide||(!model.loading&&!model.error&&!!info&&
    (info.available?(!info.remote||approved===fingerprint):!!info.unconfigured)));
  const newest=jobs.at(-1);
  const current=jobs.find(active);
  const stream=current?.state==='running'?current.id:'';
  const get=useCallback(async <T,>(path:string,body?:unknown,method:'GET'|'POST'|'PUT'=body?'POST':'GET')=>
    (await request<T>(path,{token,method,body})).data,[token]);

  useEffect(()=>{
    if (!opened) return;
    let alive=true;
    setBusy(true);
    void (async()=>{
      const [list,inbox]=await Promise.all([get<Thread[]>(threadPath),get<Review[]>(api+'/reviews')]);
      if(alive) setReviews(inbox);
      if (!alive) return;
      setThreads(list);
      const chosen=key||localStorage.getItem(pref);
      const id=list.find(t=>t.id===chosen)?.id??list[0]?.id??'';
      if(id!==key){setKey(id);return;}
      if (!id) {setJobs([]);return;}
      localStorage.setItem(pref,id);
      const result=await get<History>(threadPath+'/'+id);
      if(alive){setJobs(result.jobs); setMore(result.more);setError('');}
    })().catch(e=>{if(alive){setJobs([]);setReviews([]);setError(e.message);}})
      .finally(()=>{if(alive)setBusy(false);});
    return ()=>{alive=false;};
  },[key,get,opened,pref,threadPath,reload]);

  useEffect(()=>{
    if(!token||!stream||!opened) return;
    const ctrl=new AbortController();
    void (async()=>{
      let running=true;
      while(running&&!ctrl.signal.aborted){
        await readProgress<Job>(api+'/jobs/'+stream+'/stream',token,ctrl.signal,item=>{
          if(ctrl.signal.aborted) return;
          running=item.state==='running';
          setJobs(all=>all.map(old=>old.id===item.id&&old.revision<=item.revision?item:old));
        });
      }
    })().catch(e=>{if(!ctrl.signal.aborted){setJobs([]);setError(e.message+' 请刷新原会话，勿重复提交。');}});
    return ()=>ctrl.abort();
  },[token,stream,opened,reload]);

  useEffect(()=>{if(log.current&&bottom.current)log.current.scrollTop=log.current.scrollHeight;},[jobs,mode]);
  async function send(fn:()=>Promise<void>){
    if(fence.current||busy)return;
    fence.current=true; setBusy(true); setError('');
    try {await fn();}
    catch(e){setError((e instanceof Error?e.message:'未收到结果')+' 请刷新原会话核实，勿重复提交。');}
    finally {fence.current=false; setBusy(false);}
  }
  function switchTo(next:string){
    setJobs([]);setKey(next);setTitle(null);setText('');setMore(false);bottom.current=true;
  }
  async function create(name:string){
    const created=await get<Thread>(threadPath,{title:name});
    switchTo(created.id);
    return created.id;
  }
  function submit(){
    if(!ready||!text.trim()||current||error)return;
    accept('');
    void send(async()=>{
      const context=currentPageContext();
      const page={remote_consent:!localGuide&&info?.remote?info.consent:undefined,module:context?.module??location.pathname,warehouse_id:context?.warehouseId??scope.warehouseId,
        owner_id:context?.ownerId??scope.ownerId,kind:context?.subject?.kind,
        object_id:context?.subject?String(context.subject.id):undefined};
      const id=key||await create(text.trim().slice(0,24));
      await get<Job>(threadPath+'/'+id+'/jobs',{goal:text,template:template||undefined,client_ref:crypto.randomUUID(),page});
      setText('');bottom.current=true;refresh();
    });
  }
  const act=(job:Job,action:string)=>void send(async()=>{
    await get(api+'/jobs/'+job.id+'/'+action,{revision:job.revision}); refresh();
  });
  if(!opened) return <Button type="primary" shape="round" className="assistantEntry" icon={<RobotOutlined/>}
    onClick={()=>setMode('panel')}>助手</Button>;
  return <aside className={'assistantBox '+mode} style={{width:mode==='full'?'100%':width}} aria-label="仓储助手">
    <header><RobotOutlined/> <b>仓储助手</b>
      {mode==='panel'&&<input type="range" min="360" max="820" aria-label="调整面板宽度" value={width} onChange={e=>setWidth(+e.target.value)}/>}
      <Button type="text" aria-label="刷新会话" icon={<ReloadOutlined/>} onClick={()=>{accept('');refresh();void model.reload();}}/>
      <Button type="text" aria-label={mode==='panel'?'全屏助手':'退出全屏'} icon={mode==='panel'?<ArrowsAltOutlined/>:<ShrinkOutlined/>}
        onClick={()=>setMode(mode==='full'?'panel':'full')}/>
      <Button type="text" aria-label="最小化助手" icon={<MinusOutlined/>} onClick={()=>setMode('mini')}/>
    </header>
    <nav>{title===null?<><select aria-label="切换会话" value={key} disabled={busy} onChange={e=>switchTo(e.target.value)}>
      {threads.map(t=><option key={t.id} value={t.id}>{t.title}</option>)}</select>
      <Button aria-label="会话改名" disabled={!key||busy} icon={<EditOutlined/>} onClick={()=>setTitle(threads.find(t=>t.id===key)?.title??'')}/>
      <Button disabled={busy} icon={<PlusOutlined/>} onClick={()=>void send(async()=>{await create('新会话');})}>新会话</Button>
    </>:<><Input aria-label="会话名称" maxLength={100} value={title} onChange={e=>setTitle(e.target.value)}/>
      <Button disabled={busy||!title.trim()} onClick={()=>void send(async()=>{await get(threadPath+'/'+key,{title},'PUT');setTitle(null);refresh();})}>保存</Button>
      <Button onClick={()=>setTitle(null)}>取消</Button></>}</nav>
    <div className="assistantLog" ref={log} onScroll={e=>{const v=e.currentTarget;bottom.current=v.scrollHeight-v.scrollTop-v.clientHeight<60;}}>
      {reviews.map(r=><article key={r.id}>
        <b>委托计划 · {r.agent}</b><p>{r.goal}</p>
        <Steps steps={r.steps}/>
        {[true,false].map(accept=><Button key={String(accept)} danger={!accept} disabled={busy}
          onClick={()=>void send(async()=>{
            await get(api+'/reviews/'+r.id,{accept,digest:r.digest,revision:r.revision});refresh();
          })}>{accept?'确认并交还原代理':'拒绝计划'}</Button>)}
      </article>)}
      {more&&jobs[0]&&<Button onClick={()=>void send(async()=>{
        const older=await get<History>(threadPath+'/'+key+'?before='+jobs[0]?.id);
        setJobs(prev=>[...older.jobs,...prev]);setMore(older.more);
      })}>更早记录</Button>}
      {!newest&&!busy&&<Empty description="可查询库存、安排拣货或提出建仓计划。实物确认由现场人员完成。"/>}
      {jobs.map(job=><article key={job.id}>
        <p className="assistantGoal">{job.goal}</p>
        <Tag color={job.state==='failed'||job.state==='unknown'?'red':'blue'}>{labels[job.state]}</Tag>
        {!!job.steps?.length&&<Steps steps={job.steps}/>}
        {job.events.map((e,i)=>e.kind==='progress'&&i<job.events.length-1?null:<div key={i} className={'step '+e.kind}>
          {e.kind==='analysis'?<>助手分析 · <AnalysisText text={assistantText(e.message)} /></>:assistantText(e.message)}
          {e.kind==='tool'&&<><strong> · {terms[e.key??'']??(e.title&&/[一-鿿]/.test(e.title)?e.title:'业务回执')}</strong>{job.events.some(item=>item.kind==='brief')?<Management id={job.id} event={e}/>:<Facts data={e.result}/>}{e.has_receipt&&<Receipt id={job.id} event={e}/>}</>}
          {links(e).map(({label,to,warehouseId,ownerId})=>{
            const warehouse=warehouses.find(w=>w.id===warehouseId);
            const owner=owners.find(o=>o.id===ownerId);
            const id=JSON.stringify([to,warehouseId,ownerId]);
            if ((warehouseId!=null&&!warehouse)||(ownerId!=null&&!owner)) {
              return <span key={id}>{label} · 请核对当前授权范围</span>;
            }
            const names=[warehouse?.code,owner?.code].filter(Boolean).join(' / ');
            return <Link key={id} to={to} state={{assistantReceipt:true}} onClick={event=>{
              if (event.metaKey||event.ctrlKey||event.shiftKey||event.altKey) return;
              const next={warehouseId:warehouseId??scope.warehouseId,ownerId:ownerId??scope.ownerId};
              if (next.warehouseId!==scope.warehouseId||next.ownerId!==scope.ownerId) setScope(next);
              setMode('mini');
            }}>{label}{names?' · '+names:''} ↗</Link>;
          })}
        </div>)}
        {job.draft&&<div className="analysis">助手分析 · <AnalysisText text={assistantText(job.draft)} /></div>}
        {job.pending&&job.state!=='running'&&!job.steps?.length&&<div className="proposal"><b>{terms[job.pending.key]??'业务提案'}</b>
          <Parameters data={job.pending.payload} capability={job.pending.key}/></div>}
        {active(job)&&<Button danger disabled={busy} onClick={()=>act(job,'stop')}>停止任务</Button>}
        {job.state==='waiting_confirmation'?<Button type="primary" disabled={busy} onClick={()=>act(job,'confirm')}>
          {job.steps?.length?'确认执行整份计划':job.pending?.mode==='approval'?'确认发起独立审批':'确认执行本步'}</Button>:
          !['running','succeeded'].includes(job.state)&&!job.events.some(e=>e.kind==='declined'||(e.kind==='reference'&&job.state==='failed'))&&(!current||job===current)&&
          <Button disabled={busy} onClick={()=>act(job,'resume')}>{job.state==='unknown'?'核实原命令':'继续任务'}</Button>}
      </article>)}
    </div>
    <footer>
      {error&&<Alert type="error" message={error}/>}
      <Select aria-label="业务计划类型" value={template} onChange={setTemplate} style={{width:'100%'}}
        options={[{value:'',label:'自动识别业务目标'},{value:'build_factory',label:'制造工厂初始化'},
          {value:'create_documents',label:'采购与销售建单'},{value:'assign_pick',label:'组织拣货'},
          {value:'check_order_stock',label:'核对出库与库存'}]}/>
      {!can('copilot.use')?<small>未授权使用模型，可核对已有回执。</small>:localGuide?<small>本地查阅产品资料，不发送到模型，不执行仓储操作。</small>:info?.available?
        <small>{info.connection} · {info.model} · {info.sharing==='goal'?'仅目标和工具定义':info.sharing==='current'?'目标、页面、工具与本任务回执摘要':'本任务与同范围历史摘要'}
          {info.remote&&<label><input type="checkbox" checked={approved===fingerprint} disabled={busy||!text.trim()} onChange={e=>accept(e.target.checked?fingerprint:'')}/>同意本次按上述范围远程发送</label>}</small>:
        <small>{model.error||info?.reason||'读取模型范围中'}</small>}
      <small>{can('copilot.use')&&<Handbook/>} 页面仅供参考 · 请勿输入凭据或个人敏感信息</small>
      <div><Input.TextArea disabled={busy} aria-label="输入业务目标" autoSize={{minRows:2,maxRows:5}} maxLength={2000} value={text}
        onChange={e=>setText(e.target.value)} placeholder="例如，查询当前仓库有哪些可用库存" />
        <Tooltip title="发送目标"><Button aria-label="发送目标" type="primary" disabled={!ready||!!current||!!error||busy||!text.trim()}
          icon={<SendOutlined/>} onClick={submit}/></Tooltip></div>
    </footer>
  </aside>;
}
