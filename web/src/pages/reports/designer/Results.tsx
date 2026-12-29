import { Alert,Button,Card,Drawer,Space,Table,Typography } from 'antd';
import { useEffect,useRef,useState } from 'react';
import { useSession } from '../../../app/session-context';
import { invokeRead } from '../../../api/commands';
import { describeError } from '../../../api/errors';
import { useCapabilityRead } from '../../../components/console/useCapabilityRead';
import { cell,perUnit,point,queryKey,saveFile,type Input,type Report,type Row,type Spec } from './definition';

function Diagram({rows,spec,select}:{rows:Row[];spec:Spec;select:(r:Row)=>void}){
  const x=spec.groups[0]!, y=spec.groups[1]!, measure=spec.columns[0]!;
  const label=(r:Row,k:string)=>cell(spec.topic,k,r[k]);
  if(spec.view==='pivot'){
    const cols=[...new Set(rows.map(r=>r[y]))];
    const groups=[...new Set(rows.map(r=>r[x]))];
    return <Table size="small" pagination={false} scroll={{x:'max-content'}} rowKey="id"
      dataSource={groups.map((v,i)=>({id:i,v}))} columns={[
        {title:spec.aliases[x]??'分组',render:(_,r)=>cell(spec.topic,x,r.v)},
        ...cols.map((col,i)=>({title:cell(spec.topic,y,col),key:i,render:(_:unknown,r:{v:Row[string]|undefined})=>{
          const item=rows.find(t=>t[x]===r.v&&t[y]===col);
          return item?<Button type="link" onClick={()=>select(item)}>{label(item,measure)}</Button>:'—';
        }}))]}/>;
  }
  const values=rows.map(r=>r[measure]==null?null:Number(r[measure]));
  const max=Math.max(0,...values.map(n=>n??0)),min=Math.min(0,...values.map(n=>n??0));
  const scale=(v:number)=>160-(v-min)*140/(max-min||1);
  const width=Math.max(400,rows.length*104);
  const middle=(i:number)=>(i+0.5)*width/rows.length;
  return <div style={{overflowX:'auto'}}><svg width={width} height={212} role="img" aria-label="按当前表格排序绘制">
    <path d={`M0 ${scale(0)} H${width}`} stroke="#8994aa"/>
    {rows.map((r,i)=>{
      const v=values[i],last=values[i-1],cx=middle(i),cy=v==null?95:scale(v);
      return <g key={i} style={{cursor:'pointer'}} onClick={()=>select(r)}>
        <title>{label(r,x)+' · '+label(r,measure)}</title>
        {v!=null&&(spec.view==='bar'?<rect x={cx-18} width={36} y={Math.min(cy,scale(0))} height={Math.abs(cy-scale(0))} fill="#167a8a"/>:
          <>{last!=null&&<line x1={middle(i-1)} x2={cx} y1={scale(last)} y2={cy} stroke="#167a8a" strokeWidth={2}/>}<circle cx={cx} cy={cy} r={4} fill="#167a8a"/></>)}
        <text x={cx} y={cy+(v!=null&&v<0?16:-8)} textAnchor="middle" fontSize={12}>{label(r,measure)}</text>
        <text x={cx} y={198} textAnchor="middle" fontSize={12}>{label(r,x).slice(0,11)}</text>
      </g>;
    })}
  </svg></div>;
}

export function Results({input,snapshot,drill}:{input:Input;snapshot?:string;drill?:Row}){
  const {token}=useSession();
  const [page,move]=useState(1);
  const [picked,pick]=useState<Row>();
  const [error,fail]=useState('');
  const [busy,wait]=useState(false);
  const active=useRef(false);
  useEffect(()=>{active.current=true;return()=>{active.current=false}},[]);
  const s=input.design;
  const diagram=!drill&&!['summary','detail'].includes(s.view);
  const limit=diagram?200:30;
  const [frozen,freeze]=useState(snapshot);
  const params={action:"query",...input,drill,limit,offset:(page-1)*limit,snapshot:frozen};
  const result=useCapabilityRead<Report>(queryKey,params);
  const report=result.data;
  if(result.loading)return <Card loading/>;
  if(result.error)return <Alert type="error" message={result.error}/>;
  if(!report||!token)return null;
  const grouped=!drill&&s.view!=='detail';
  const fields=report.order.map(k=>({key:k,title:report.columns[k],render:(_:unknown,r:Row)=>cell(s.topic,k,r[k])}));
  async function download(format:'csv'|'xlsx'){
    wait(true);fail('');
    try{
      const file=await invokeRead<Report>(token!,queryKey,{...params,format,snapshot:report!.snapshot});
      if(active.current&&file.result.file)saveFile(report!.info.title,format,file.result.file);
    }catch(e){if(active.current)fail(describeError(e))}finally{if(active.current)wait(false)}
  }
  return <Card title={report.info.title+' · '+report.total+' 行'} extra={<Space wrap style={{paddingRight:88}}>
    <Button loading={busy} onClick={()=>download('csv')}>完整 CSV</Button>
    <Button loading={busy} onClick={()=>download('xlsx')}>完整 Excel</Button>
  </Space>}>
    {error&&<Alert type="error" message={error}/>}
    <Typography.Paragraph type="secondary">本次源记录 {report.matched} 条 · 查询于 {new Date(report.as_of).toLocaleString()} · {report.info.source}</Typography.Paragraph>
    {diagram&&report.total>limit&&<Alert type="warning" message="分组超过 200 行，已保留分页明细。请缩小范围后绘图。"/>}
    {diagram&&report.total<=limit&&perUnit(report.rows).map(([unit,rows])=><Card key={unit} size="small"
      title={s.groups.map(g=>report.columns[g]).join(' × ')+' · '+report.columns[s.columns[0]!]+'（'+unit+'）'}>
      <Diagram spec={s} rows={rows} select={pick}/>
    </Card>)}
    <Table size="small" scroll={{x:'max-content'}} rowKey="index" dataSource={report.rows.map((r,i)=>({...r,index:String(i)}))}
      columns={grouped?[...fields,{key:'drill',title:'凭据',render:(_,r:Row)=><Button type="link" onClick={()=>pick(r)}>下钻</Button>}]:fields}
      pagination={{current:page,pageSize:limit,total:report.total,showSizeChanger:false,onChange:n=>{freeze(report.snapshot);move(n)}}}/>
    <Drawer width="85%" open={!!picked} onClose={()=>pick(undefined)} title="汇总原始明细">
      {picked&&<Results input={input} snapshot={report.snapshot} drill={point(picked,s.groups)}/>}
    </Drawer>
  </Card>;
}
