import {Alert,Button,Card,DatePicker,Descriptions,Drawer,Empty,Form,Input,Pagination,Select,Space,Spin,Tag,Timeline,Typography} from 'antd';
import {ArrowDownOutlined,DownloadOutlined,NodeIndexOutlined} from '@ant-design/icons';
import {useEffect,useRef,useState} from 'react';
import dayjs,{type Dayjs} from 'dayjs';
import {useSession} from '../../app/session-context';
import {invokeRead,queryCommand} from '../../api/commands';
import {describeError} from '../../api/errors';
import {ObjectPicker} from '../../components/console/ObjectPicker';
import {useCapabilityRead} from '../../components/console/useCapabilityRead';
import {complete,csv,display,fields,topics,type Entry,type Result} from './eventFacts';

const key='CAP-AUD-003';
type Query=Record<string,unknown>;
type Filters={term?:string;actor?:string;task?:string;hu?:string;duty?:string;range?:[Dayjs,Dayjs]};
const duties=['库存过账','现场作业','入库经办','出库经办','生产物流','异常处置','盘点管理','策略配置','质量判定','流程办理','集成运营'];
const time=(value?:string|null)=>value?new Date(value).toLocaleString():'未知';
function download(file:string,text:string,mime:string){
  const src=URL.createObjectURL(new Blob([text],{type:mime}));
  const link=document.createElement('a');link.href=src;link.download=file;link.click();
  setTimeout(()=>URL.revokeObjectURL(src),1000);
}
export function EventCenter(){
  const {scope,canAll}=useSession();
  const [form]=Form.useForm<Filters>();
  const [owner,setOwner]=useState(scope.ownerId);
  const [topic,setTopic]=useState('stock');
  const [query,change]=useState<Query>({});
  if(!scope.warehouseId)return <Alert type="info" message="请先选择追溯仓库。"/>;
  const base={action:'events',warehouse_id:scope.warehouseId,owner_id:owner,topic};
  const available=topics.filter(t=>canAll(t.needs));
  function navigate(value:string,filter:Query){setTopic(value);change(filter)}
  return <Space direction="vertical" size={16} style={{width:'100%'}}>
    <Space wrap>
      <ObjectPicker kind="owner" value={owner} disabled={!!scope.ownerId} placeholder="选择追溯货主"
        onChange={v=>{setOwner(v);change({})}} style={{width:220}}/>
      <Select aria-label="业务主题" style={{width:185}} value={topic} options={available}
        onChange={v=>navigate(v,{})}/>
      <Typography.Text type="secondary">仅显示有权查询的主题。历史缺少凭证时，来源显示为未知。</Typography.Text>
    </Space>
    {owner&&available.some(t=>t.value===topic)?<>
      <Form form={form} layout="inline" key={"filters"+JSON.stringify({...base,...query})} style={{gap:10}} onFinish={(v:Filters)=>{
        const {range,...rest}=v;
        const criteria:Query=Object.fromEntries(Object.entries(rest).filter(([,s])=>s?.trim()).map(([k,s])=>[k,s?.trim()]));
        if(range){criteria.since=range[0].toISOString();criteria.until=range[1].toISOString()}
        change(criteria);
      }} initialValues={{term:query.term,actor:query.actor,task:query.task,hu:query.hu,duty:query.duty,range:query.since?[dayjs(String(query.since)),dayjs(String(query.until))]:undefined}}>
        <Form.Item name="term"><Input allowClear placeholder="单据、批次、物料或消息号" style={{width:230}}/></Form.Item>
        <Form.Item name="actor"><Input allowClear placeholder="执行人账号" style={{width:130}}/></Form.Item>
        <Form.Item name="task"><Input allowClear placeholder="任务号" style={{width:145}}/></Form.Item>
        <Form.Item name="hu"><Input allowClear placeholder="容器编码" style={{width:135}}/></Form.Item>
        <Form.Item name="duty"><Select allowClear placeholder="岗位职责" options={duties.map(value=>({value,label:value}))} style={{width:145}}/></Form.Item>
        <Form.Item name="range"><DatePicker.RangePicker showTime placeholder={['开始时间','截止时间（不含）']}/></Form.Item>
        <Button htmlType="submit" type="primary">查找事件</Button>
        <Button onClick={()=>{form.resetFields();change({})}}>清除条件</Button>
      </Form>
      {!!(query.chain||query.ledger_id||query.identity_id||query.since)&&
        <Alert showIcon type="info" message={query.chain?'正在按同一业务对象追溯':query.ledger_id?'正在查找这条流水的业务来源':query.identity_id?'正在按同一库存身份追溯':time(String(query.since))+' 至 '+time(String(query.until))}/>}
      <Results key={"results"+JSON.stringify({...base,...query})} base={base} query={query} navigate={navigate}/>
    </>:<Empty description="选择货主后可查业务时间线"/>}
  </Space>
}
type Nav=(topic:string,filter:Query)=>void;

function Results({base,query,navigate}:{base:Query;query:Query;navigate:Nav}){
  const [page,turn]=useState(1);
  const [item,open]=useState<Entry>();
  const payload={...base,...query,verify_set:true};
  const report=useCapabilityRead<Result>(key,{...payload,offset:(page-1)*12,limit:12});
  const {token}=useSession();
  const [busy,setBusy]=useState(false);
  const [warning,warn]=useState('');
  const mounted=useRef(true);
  useEffect(()=>{mounted.current=true;return()=>{mounted.current=false}},[]);
  const data=report.data;
  async function save(){
    if(!data||!token)return;
    setBusy(true);warn('');
    try{
      const rows=await complete(data.result,async(offset)=>{
        if(!mounted.current)throw Error('查询已切换');
        return (await invokeRead<Result>(token,key,{...payload,offset,limit:200})).result;
      });
      if(mounted.current)download('业务事件.csv',csv(rows),'text/csv;charset=utf-8');
    }catch(e){warn(e instanceof Error?e.message:describeError(e))}
    finally{setBusy(false)}
  }
  const meta=data?.result;
  return <Card title={'业务时间线'+(meta?' · '+meta.total+' 条':'')} extra={<Space>
    <Button loading={report.loading} onClick={()=>void report.reload()}>刷新事件</Button>
    <Button icon={<DownloadOutlined/>} loading={busy} disabled={!meta?.total||report.loading} onClick={()=>void save()}>导出全部匹配</Button>
    </Space>}>
    {warning&&<Alert type="warning" message={warning}/>}
    {report.error?<Alert type="error" message={report.error}/>:report.loading?<Spin/>:
    data?.rows.length?<Timeline style={{paddingTop:12}} items={data.rows.map(row=>({
      key:row.event_key,color:row.source==='stock_ledger'?'green':'blue',
      children:<div style={{display:'flex',gap:10,alignItems:'start',justifyContent:'space-between',flexWrap:'wrap'}}>
        <div style={{flex:'1 1 320px',overflowWrap:'anywhere'}}>
          <Space wrap><Typography.Text type="secondary">{time(row.occurred_at)}</Typography.Text>
            <strong>{row.title}</strong><Tag>{row.document}</Tag>{row.task&&<Tag>{row.task}</Tag>}</Space>
          <div>{row.duty} · {row.actor??'未知'} {row.hu&&' · '+row.hu}</div>
          <Typography.Text type="secondary">{fields(row).filter(([k])=>!k.includes('摘要')).slice(0,5).map(([k,v])=>k+' '+v).join(' · ')}</Typography.Text>
        </div>
        <Button icon={<NodeIndexOutlined/>} onClick={()=>open(row)}>追溯凭证</Button>
      </div>}))}/>:<Empty description="当前范围内无匹配事件"/>}
    {!!meta&&meta.total>12&&<Pagination current={page} total={meta.total} pageSize={12} showSizeChanger={false} onChange={turn}/>}
    <Drawer open={!!item} title="事件关系与证据" width={650} onClose={()=>open(undefined)}>
      {item&&<Proof key={item.event_key} row={item} base={base} open={open}
        navigate={(topic,q)=>{open(undefined);navigate(topic,q)}}/>}
    </Drawer>
  </Card>
}

function Proof({row,base,open,navigate}:{row:Entry;base:Query;open:(row:Entry)=>void;navigate:Nav}){
  const {token,canAll}=useSession();
  const [error,warn]=useState('');
  const [busy,wait]=useState(false);
  const [page,turn]=useState(1);
  const guard=useRef<AbortController|null>(null);
  useEffect(()=>()=>guard.current?.abort(),[]);
  async function original(){
    if(!row.command_ref||!token)return;
    const controller=new AbortController();guard.current=controller;
    wait(true);warn('');
    try{
      const ret=await queryCommand(token,encodeURIComponent(row.command_ref),{signal:controller.signal});
      if(controller.signal.aborted)return;
      if(ret.state==='executed'&&ret.lookup.command_ref===row.command_ref){
        download('原始业务回执.json',JSON.stringify(ret.lookup,null,2),'application/json');
      }else warn('原回执无法读取，请核实当前账号、权限范围和委托状态。');
    }finally{wait(false)}
  }
  const secondary=row.detail.score_parent;
  const parent=row.parent_key;
  const following=useCapabilityRead<Result>(key,{...base,parent_key:row.event_key,limit:5,offset:(page-1)*5});
  const refs=[...new Set([parent,secondary].filter(v=>typeof v==='string'))] as string[];
  const relevant=String(row.detail.movement??'');
  const sourceTopic=relevant.startsWith('production_')?'production':relevant==='count_adjustment'?'counting':
    relevant.startsWith('hu_')||relevant==='scrap'?'incident':
    ['pick','shipment','pick_reverse'].includes(relevant)?'outbound':'inbound';
  const reach=topics.filter(t=>canAll(t.needs)&&t.value!==base.topic);
  return <Space direction="vertical" size={14} style={{width:'100%'}}>
    <Space wrap>
      <Button onClick={()=>navigate(String(base.topic),{chain:row.chain})}>同一业务全过程</Button>
      {row.identity_id&&<Button onClick={()=>navigate('stock',{identity_id:row.identity_id})}>同一库存身份</Button>}
      {row.hu&&<Button onClick={()=>navigate('stock',{hu:row.hu})}>同一容器</Button>}
      {row.task&&<Button onClick={()=>navigate(String(base.topic),{task:row.task})}>同一任务</Button>}
      {!!row.detail.ledger_id&&<Select placeholder="按此流水查来源" style={{width:178}}
        options={reach.filter(t=>['stock','outbound','production','inbound','incident','counting'].includes(t.value))
          .sort((a,b)=>Number(b.value===sourceTopic)-Number(a.value===sourceTopic))}
        onChange={v=>navigate(v,{ledger_id:row.detail.ledger_id})}/>}
      {row.source==='integration_inbox'&&row.detail.number&&row.detail.category==='production'&&
        reach.some(t=>t.value==='production')&&<Button onClick={()=>navigate('production',{document:row.detail.number})}>核实工单</Button>}
    </Space>
    <div style={{textAlign:'center',background:'var(--ant-color-fill-quaternary, #f5f8fb)',padding:16,borderRadius:10}}>
      <Typography.Text type="secondary">直接依据</Typography.Text>
      {refs.length?refs.map(ref=><Cause key={ref} code={ref} base={base} open={open}/>):<div>未知或无上游记录</div>}
      <ArrowDownOutlined style={{margin:8}}/>
      <div><Tag color="blue" style={{padding:8,whiteSpace:'normal',overflowWrap:'anywhere'}}>{row.title} · {row.document}</Tag></div>
      <ArrowDownOutlined style={{margin:8}}/>
      <div>直接后续</div>
      {following.loading?<Spin/>:following.error?<Alert type="error" message={following.error}/>:
       following.data?.rows.length?<Space wrap style={{justifyContent:'center'}}>
         {following.data.rows.map(r=><Edge key={r.event_key} item={r} open={open}/>)}
         {following.data.result.total>5&&<Pagination simple current={page} onChange={turn} pageSize={5} showSizeChanger={false} total={following.data.result.total}/>}
       </Space>:<Typography.Text type="secondary">当前主题未查到直接后续</Typography.Text>}
    </div>
    <Descriptions size="small" column={1} bordered items={[
      ['发生时间',time(row.occurred_at)],['记录时间',time(row.recorded_at)],['岗位职责',row.duty],
      ['业务经办',row.actor],['调用主体',row.executor],['主体类型',row.actor_type&&display('actor_type',row.actor_type)],
      ['委托人',row.delegated_by],['关联任务',row.task],['容器',row.hu],...fields(row),
    ].map(([label,value],i)=>({key:i,label,children:value||'未知'}))}/>
    {row.command_ref?<Button onClick={()=>void original()} loading={busy}>下载本人原始回执</Button>:
      <Typography.Text type="secondary">当前身份没有可回读的原命令凭据。</Typography.Text>}
    {error&&<Alert type="warning" message={error}/>}
  </Space>
}
function Edge({item,open}:{item:Entry;open:(row:Entry)=>void}){
  return <Button style={{height:'auto',whiteSpace:'normal',maxWidth:'100%'}} onClick={()=>open(item)}>
    {item.title} · {time(item.occurred_at)} {item.detail.change??item.detail.actual??item.detail.portion??''} {item.detail.unit??''}</Button>
}
function Cause({code,base,open}:{code:string;base:Query;open:(row:Entry)=>void}){
  const prev=useCapabilityRead<Result>(key,{...base,event_key:code});
  const original=prev.data?.rows[0];
  return <div>{prev.loading?<Spin/>:prev.error?<Alert type="error" message={prev.error}/>:
    original?<Edge item={original} open={open}/>:<span>当前授权范围内无法核实</span>}</div>;
}
