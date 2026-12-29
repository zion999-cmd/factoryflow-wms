import { Alert,Button } from 'antd';
import {useEffect,useRef,useState} from 'react';
import {useSession} from '../app/session-context';
import {request} from '../api/http';
import {invokeRead} from '../api/commands';
import {describeError} from '../api/errors';
import {saveFile} from '../pages/reports/designer/definition';
import {labels as differences} from '../pages/reports/statements/statement';

type Row=Record<string,unknown>;
type Report={snapshot:string;info:{title:string;source:string;formula:string;measures:string[]};matched:number;
  file:string;since?:string;until?:string;as_of:string;order:string[];columns:Record<string,string>;rows:Row[];total:number};
type Evidence={payload:Row;result:Report};
const show=(value:unknown)=>value==null?'未知':String(value);
const at=(value:unknown)=>new Date(String(value)).toLocaleString();

function table(labels:Record<string,string>,rows:Row[]){
  return <div className="briefTable"><table><thead><tr>{Object.entries(labels).map(([k,l])=><th key={k}>{l}</th>)}</tr></thead>
    <tbody>{rows.map((r,i)=><tr key={i}>{Object.keys(labels).map(k=><td key={k}>{show(r[k])}</td>)}</tr>)}</tbody></table>
    {!rows.length&&<small>本次没有匹配的明细。</small>}</div>;
}

function Bars({report:r}:{report:Report}){
  const measure=r.order.find(k=>r.info.measures.includes(k));
  if(!measure||r.rows.length!==r.total||r.rows.length<2||new Set(r.rows.map(v=>v.unit)).size>1)return null;
  const values=r.rows.map(row=>Number(row[measure]));
  const max=Math.max(...values);
  if(!max||r.rows.some(row=>row[measure]==null)||values.some(n=>!Number.isFinite(n)||n<0))return null;
  return <figure><figcaption>{r.columns[measure]} · {show(r.rows[0]?.unit)}</figcaption>
    {r.rows.map((row,i)=><div key={i}>{r.order.filter(k=>!r.info.measures.includes(k)&&k!=='unit').map(k=>show(row[k])).join(' / ')}
      <progress value={values[i]} max={max}/> {show(row[measure])}</div>)}</figure>;
}

function ReportView({data:r,path}:{data:Report;path:string}){
  const {token}=useSession();
  const [error,fail]=useState('');
  const [busy,wait]=useState(false);
  const active=useRef(false);
  useEffect(()=>{active.current=true;return()=>{active.current=false}},[]);
  async function download(){
    if(!token||busy)return;
    fail('');wait(true);
    try{
      const {data:{payload,result}}=await request<Evidence>(path,{token,method:'GET'});
      const response=await invokeRead<Report>(token,'CAP-RPT-023',{
        action:'query',design:payload.design,warehouse_id:payload.warehouse_id,owner_id:payload.owner_id,
        ...(result.since?{since:result.since,until:result.until}:{}),snapshot:result.snapshot,format:'xlsx'
      });
      if(active.current)saveFile('经营分析-'+r.info.title,'xlsx',response.result.file);
    }catch(e){fail(describeError(e))}finally{wait(false)}
  }
  const headings=Object.fromEntries(r.order.map(k=>[k,r.columns[k]??"未命名列"]));
  return <>
    <strong>{r.info.title}</strong><div>{r.since?at(r.since)+' 至 ': '查询于 '}{at(r.until??r.as_of)}</div>
    <div>{r.info.source} · {r.matched} 条来源</div>
    {table(headings,r.rows)}
    <div>展示 {r.rows.length} / {r.total} 行</div><Bars report={r}/>
    <details><summary>指标口径</summary>{r.info.formula}</details>
    <Button size="small" loading={busy} onClick={download}>导出完整报表</Button>
    {error&&<Alert type="error" message={error}/>}
  </>;
}

function render(key:string,d:Row,path:string){
  if(key==='CAP-RPT-023'&&d.info)return <ReportView data={d as Report} path={path}/>;
  if(key==='CAP-RPT-026'){
    const {rows,batch:b,total}=d.data as {rows:Row[];batch:Row;total:number};
    return <><strong>{show(b.title)} · 第 {show(b.version)} 版</strong>
      <div>内部截止 {at(b.internal_until)} · 对方截止 {at(b.external_until)}</div>
      {table({doc:'订单',line:'行',sku:'物料',uom:'单位',status:'结论',ours:'内部实绩',theirs:'对方实绩',delta:'实绩差异',why:'说明'},
        rows.map(r=>({...r,why:r.reason??'—',status:differences[String(r.status)],ours:(r.internal as Row)?.delivery,
          theirs:(r.external as Row)?.delivery,delta:(r.delta as Row)?.delivery})))}
      展示 {rows.length} / {total} 行 · 差异为对方减内部。复核请回原批次办理。</>;
  }
  if(key==='CAP-ALR-001'){
    const rows=d.rows as Row[];
    return <><strong>已下达工单物料缺口</strong><p>预警中心实时核实 · {at(d.as_of)}</p>
      {table({reference:'工单',sku:'物料',basis:'缺料依据',since:'需求时间'},rows)}
      展示 {rows.length} / {show(d.total)} 行</>;
  }
  if(key==='CAP-CFG-005'){
    const state:Record<string,string>={pass:'通过',warning:'提示',blocker:'需处理',unknown:'未知',not_applicable:'不适用'};
    return <>展示 {(d.checks as Row[]).length} 项，全部检查请查看原始回执或实施检查。{table({name:'检查项',status:'结果',detail:'依据',fix:'建议'},(d.checks as Row[]).map(r=>({...r,status:state[String(r.status)],fix:r.fix??'—'})))}</>;
  }
  return table({occurred_at:'发生时间',document:'单据',title:'事件',hu:'容器',task:'任务'},d.rows as Row[]);
}

export function Management({id,event:e}:{id:string;event:{ref?:string;key?:string;payload?:Row;result?:Row}}){
  const {warehouses,owners}=useSession();
  const wh=warehouses.find(x=>x.id===e.payload?.warehouse_id);
  const owner=owners.find(x=>x.id===e.payload?.owner_id);
  if(!e.key||!e.result||!e.ref)return null;
  return <div className="managementBrief"><p>{wh?.name??'原仓库'} · {owner?.name??'原货主'}</p>
    {render(e.key,e.result,'/v1/copilot/jobs/'+id+'/receipts/'+e.ref)}</div>;
}
