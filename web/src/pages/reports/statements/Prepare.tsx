import {Alert,Button,Card,Checkbox,Collapse,DatePicker,Input,Space,Typography} from 'antd';
import dayjs,{type Dayjs} from 'dayjs';
import {useState} from 'react';
import {columns,date,events,labels,useRead,useCommit,type Fields,type Rule,type Scope,type Policy,type Summary} from './statement';

type Props={scope:Scope;rule?:Rule;done:()=>void};
function Pairs({names,values,edit}:{names:Record<string,string>;values:Record<string,string>;edit:(v:Record<string,string>)=>void}){
  return <Space wrap>{Object.entries(names).map(([k,label])=><label key={k}>{label}
    <Input maxLength={80} value={values[k]??''} placeholder={k==='amount'?'不导入':label} onChange={e=>{
      const next={...values};if(e.target.value)next[k]=e.target.value;else delete next[k];edit(next);
    }}/></label>)}</Space>;
}
function Binding({fields,rows,edit}:{fields:Record<string,string>;rows:Record<string,string>[];edit:(r:Record<string,string>[])=>void}){
  return <Space direction="vertical">
    {rows.map((r,i)=><Space key={i} wrap>
      {Object.entries(fields).map(([key,title])=><Input key={key} maxLength={180} placeholder={title} value={r[key]??''}
        onChange={e=>edit(rows.map((v,j)=>j===i?{...v,[key]:e.target.value}:v))}/>)}
      <Button type="link" onClick={()=>edit(rows.filter((_,j)=>j!==i))}>移除</Button>
    </Space>)}
    <Button onClick={()=>edit([...rows,{}])}>添加{Object.keys(fields).length===2?'物料':'单据行'}映射</Button>
  </Space>;
}

function Preview({fields,done}:{fields:Fields;done:()=>void}){
  const publishing=fields.action==='preview_rule';
  const {error,data}=useRead<Summary&{version:number;title:string;columns:Record<string,string>}>(fields);
  const action=useCommit(done);
  if(error)return <Alert type="error" message={error}/>;
  if(!data)return <Card loading/>;
  return <Card title={publishing?`即将发布 · ${data.title} 第 ${data.version} 版`:'核对预览'}>
    {publishing?<p>外部列名 {Object.values(data.columns).join('、')}</p>:<Overview batch={data}/>}
    {action.error&&<Alert type="error" message={action.error}/>}
    <Button loading={action.busy} type="primary" onClick={()=>action.commit({...fields,action:publishing?'publish':'import',digest:data.digest})}>
      {publishing?'确认发布模板':'确认导入并留存证据'}</Button>
  </Card>;
}
export function RuleForm({scope,rule,done}:Props){
  const [title,name]=useState(rule?.title??'');
  const [policy,change]=useState<Policy>(rule?.policy??{same_items:false,same_lines:false,columns:{},items:[],lines:[]});
  const [preview,show]=useState<Fields>();
  function patch(v:Partial<Policy>){show(undefined);change({...policy,...v})}
  return <Card title={rule?'更新映射 · '+rule.title:'新建对账模板'}>
    <Space direction="vertical" style={{width:'100%'}}>
      <Input placeholder="对账模板名称" value={title} disabled={!!rule} maxLength={80} onChange={e=>{show(undefined);name(e.target.value)}}/>
      <Checkbox checked={policy.same_items} onChange={e=>patch({same_items:e.target.checked})}>双方共用物料编码</Checkbox>
      <Binding rows={policy.items} fields={{external:'对方物料',sku:'内部物料'}} edit={items=>patch({items})}/>
      <Checkbox checked={policy.same_lines} onChange={e=>patch({same_lines:e.target.checked})}>双方共用订单号及行号</Checkbox>
      <Binding rows={policy.lines} fields={{external:'对方订单',position:'对方行号',doc:'内部订单',line:'内部行号'}} edit={lines=>patch({lines})}/>
      <Collapse items={[{key:'columns',label:'自定义文件列名及业务类型',children:<>
        <Pairs names={{...columns,amount:'外部金额'}} values={policy.columns} edit={v=>patch({columns:v})}/>
        <h4>外部业务类型</h4><Pairs names={events} values={policy.events??{}} edit={v=>patch({events:v})}/></>}]} />
      <Button disabled={!title.trim()||(!policy.same_items&&!policy.items.length)||(!policy.same_lines&&!policy.lines.length)}
        onClick={()=>show({...scope,title,policy,version:rule?.version??0,action:'preview_rule'})}>预览模板</Button>
      {preview&&<Preview fields={preview} done={done}/>}
    </Space>
  </Card>;
}
export function Overview({batch:b}:{batch:Summary}){
  return <>
    <p>内部截止 {date(b.internal_until)} · {b.internal_rows} 条凭据 外部截止 {date(b.external_until)} · {b.source_rows} 行，截止后排除 {b.excluded} 行</p>
    <p>{Object.entries(b.counts).map(([k,n])=><Typography.Text key={k} type={k==='matched'?'success':'warning'}>{labels[k]} {n} </Typography.Text>)}</p>
  </>;
}
export function ImportForm({scope,rule,done}:Props&{rule:Rule}){
  const [file,set]=useState<File>();
  const [inside,internal]=useState<Dayjs|null>(()=>dayjs());
  const [outside,external]=useState<Dayjs|null>(()=>dayjs());
  const [preview,show]=useState<Fields>();
  const [reading,wait]=useState(false);
  const [error,fail]=useState('');
  async function read(){
    if(!file||!inside||!outside)return;
    wait(true);show(undefined);fail('');
    try{
      if(file.size>512000)return fail('文件超过 500 KiB，请核实范围。');
      const csv=new window.TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(await file.arrayBuffer());
      show({...scope,rule_id:rule.rule_id,action:'preview',filename:file.name,csv,external_until:outside.toISOString(),internal_until:inside.toISOString()});
    }catch{fail('读取失败，请使用 UTF-8 编码的 CSV。')}finally{wait(false)}
  }
  return <Card title={`导入对账单 · ${rule.title} 第 ${rule.version} 版`}>
    <p>双方截止前累计，时间带时区。每项实绩单独一行，冲销使用正数量。最多 2000 行、500 KiB。</p>
    <p>UTF-8 CSV 表头 <Typography.Text copyable>{Object.values({...columns,...rule.policy.columns}).join(',')}</Typography.Text></p>
    <p>业务类型 {Object.values({...events,...rule.policy.events}).join('、')}</p>
    <Space wrap>
      <label>内部截止 <DatePicker disabled={reading} showTime value={inside} onChange={d=>{internal(d);show(undefined)}}/></label>
      <label>外部截止 <DatePicker disabled={reading} showTime value={outside} onChange={d=>{external(d);show(undefined)}}/></label>
      <input aria-label="选择对账文件" type="file" accept=".csv" disabled={reading} onChange={e=>{set(e.target.files?.[0]);show(undefined)}}/>
      <Button disabled={!file||!inside||!outside} loading={reading} onClick={read}>预览差异</Button>
    </Space>
    {error&&<Alert type="error" message={error}/>}
    {preview&&<Preview key={JSON.stringify([preview.internal_until,preview.external_until])} fields={preview} done={done}/>}
  </Card>;
}
