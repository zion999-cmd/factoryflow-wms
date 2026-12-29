import { Alert,Button,Card,Input,Select,Space,Table,Typography } from 'antd';
import {useEffect,useRef,useState} from 'react';
import {usePageBusinessContext} from '../../../copilot/page-context';
import {useSession} from '../../../app/session-context';
import {invokeRead} from '../../../api/commands';
import {describeError} from '../../../api/errors';
import {saveFile} from '../designer/definition';
import {Overview} from './Prepare';
import {columns,date,decision,events,labels,READ,useRead,useCommit,type Page,type Reply,type Batch,type Scope} from './statement';

const views={rows:'匹配与差异',internal:'内部凭据',source:'外部原始行',normalized:'映射与换算'};
type View=keyof typeof views;
const fields:Record<View,Record<string,string>>={
  rows:{status:'结论',doc:'订单',line:'行号',sku:'物料',uom:'单位',reason:'说明',event_id:'外部事件',ref:'内部凭据'},
  source:{number:'来源行',...columns,amount:'外部金额'},
  internal:{doc:'订单',line:'行号',sku:'物料',event:'业务类型',at:'发生时间',ref:'凭据',qty:'数量',uom:'单位',proof:'过账引用'},
  normalized:{number:'来源行',status:'处理',reason:'原因',target:'订单',position:'行号',material:'物料',type:'类型',unit:'单位',converted:'换算后数量'}
};
const titles:Record<string,string>={...labels,excluded:'截止排除',included:'已累计',...events,unproven:'来源待核实'};
type Entry={internal?:Record<string,string>;external?:Record<string,string>;delta?:Record<string,string>};
function Quantities({row}:{row:Entry}){
  return <table className="ant-table" style={{width:'100%'}}><thead><tr>
    {['核对项目','内部','对方','差异（对方减内部）'].map(s=><th key={s}>{s}</th>)}</tr></thead>
    <tbody>{Object.entries({...events,net:'履行净额',open:'原要求减已履行'}).map(([k,v])=>
      <tr key={k}><td>{v}</td>{[row.internal,row.external,row.delta].map((g,i)=><td key={i}>{g?.[k]??'—'}</td>)}</tr>)}</tbody></table>;
}
function Verify({scope,b,done}:{scope:Scope;b:Batch;done:()=>void}){
  const {can,session}=useSession();
  const {commit,busy,error}=useCommit(done);
  const [opinion,set]=useState('');
  if(b.review)return <Alert message={decision(b)+' · '+b.review.actor+' · '+date(b.review.at)} description={b.review.opinion}/>;
  if(!can('report.verify')||session?.principal_id===b.actor)return <p>需其他复核人独立办理。</p>;
  const review=(value:string)=>commit({...scope,action:'review',batch_id:b.batch_id,digest:b.digest,opinion,decision:value});
  return <Space wrap>
    <Input maxLength={512} value={opinion} onChange={e=>set(e.target.value)} placeholder="核实依据及处理意见"/>
    {Object.keys(b.counts).every(k=>k==='matched')&&<Button disabled={!opinion.trim()||busy} onClick={()=>review('confirmed')}>确认核对一致</Button>}
    <Button disabled={!opinion.trim()||busy} onClick={()=>review('disputed')}>登记异议</Button>
    {error&&<Alert type="error" message={error}/>}
  </Space>;
}
export function Details({scope,batch,done}:{scope:Scope;batch:Batch;done:()=>void}){
  usePageBusinessContext({module:'reports',warehouseId:scope.warehouse_id,ownerId:scope.owner_id,
    subject:{kind:scope.side==='customer'?'customer_statement':'supplier_statement',id:scope.partner_id+'-'+batch.batch_id,label:batch.title}});
  const [view,select]=useState<View>('rows');
  const [status,filter]=useState<string>();
  const [page,step]=useState(1);
  const {token,can}=useSession();
  const [error,fail]=useState('');
  const live=useRef(false);
  useEffect(()=>{live.current=true;return()=>{live.current=false}},[]);
  const target={...scope,batch_id:batch.batch_id};
  const {data,error:problem,loading}=useRead<Page<Entry>&{total:number;batch:Batch}>({...target,action:'detail',view,status,offset:(page-1)*30});
  async function download(){
    if(!token)return;
    fail('');
    try{
      const resp=await invokeRead<Reply<{file:string}>>(token,READ,{...target,action:'export'});
      if(live.current)saveFile('对账明细-'+batch.title,'csv',resp.result.data.file);
    }catch(e){fail(describeError(e))}
  }
  return <Card title={batch.filename+' · '+batch.title+' 第 '+batch.version+' 版'} extra={<Button onClick={download}>导出整批 CSV</Button>}>
    {can('copilot.use')&&<p>可在仓储助手中提问“解释当前对账批次的签收差异”。复核仍需本人办理。</p>}
    {(problem||error)&&<Alert type="error" message={problem||error}/>}
    {data&&<><Overview batch={data.batch}/><Typography.Paragraph copyable>来源摘要 {data.batch.source_sha256}</Typography.Paragraph>
      <Verify scope={scope} b={data.batch} done={done}/></>}
    <Space wrap style={{marginBlock:16}}>
      {Object.entries(views).map(([k,v])=><Button key={k} type={view===k?'primary':'default'} onClick={()=>{filter(undefined);step(1);select(k as View)}}>{v}</Button>)}
      {view==='rows'&&<Select allowClear placeholder="筛选结论" style={{width:180}} value={status} onChange={v=>{step(1);filter(v)}}
        options={Object.entries(labels).map(([value,label])=>({value,label}))}/>}
    </Space>
    <Table size="small" key={view+'-'+page+'-'+status} loading={loading} scroll={{x:'max-content'}}
      dataSource={data?.rows.map((r,i)=>({...r,key:i}))} pagination={{current:page,total:data?.total,pageSize:30,onChange:step,showSizeChanger:false}}
      expandable={view==='rows'?{rowExpandable:r=>!!r.internal,expandedRowRender:r=><Quantities row={r}/>}:undefined}
      columns={Object.entries(fields[view]).map(([k,title])=>({title,dataIndex:k,render:(v?:string)=>{
        if(view!=='source'&&['status','event','type'].includes(k))return titles[v??'']??'—';
        return v??'—';
      }}))}/>
  </Card>;
}
