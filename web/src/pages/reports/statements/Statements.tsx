import { Alert,Button,Card,Input,List,Select,Space } from 'antd';
import {useState} from 'react';
import {useSession} from '../../../app/session-context';
import {ObjectPicker} from '../../../components/console/ObjectPicker';
import {Details} from './Details';
import {ImportForm,RuleForm} from './Prepare';
import {date,decision,useRead,type Batch,type Scope,type Rule,type Page} from './statement';

type Partner={id:number;code:string;name:string};
function Pager({page,more,step}:{page:number;more?:boolean;step:(n:number)=>void}){
  if(!page&&!more)return null;
  return <Space><Button disabled={!page} onClick={()=>step(page-1)}>上一页</Button>第 {page+1} 页<Button disabled={!more} onClick={()=>step(page+1)}>下一页</Button></Space>;
}
export function Statements(){
  const {scope,can}=useSession();
  const [owner,choose]=useState(scope.ownerId);
  const [side,change]=useState(can('inbound.read')?'supplier':'customer');
  if(!scope.warehouseId)return <Alert type="info" message="请先选择对账仓库。"/>;
  return <Space direction="vertical" size={16} style={{width:'100%'}}>
    <Space wrap>
      <ObjectPicker kind="owner" value={owner} disabled={!!scope.ownerId} placeholder="选择对账货主" onChange={choose} style={{width:240}}/>
      <Select aria-label="对账方向" value={side} onChange={change} style={{width:170}} options={[
        {label:'供应商 · 采购',value:'supplier',disabled:!can('inbound.read')},
        {label:'客户 · 销售',value:'customer',disabled:!can('outbound.read')}]}/>
    </Space>
    {owner&&<Parties key={side+owner} base={{warehouse_id:scope.warehouseId,owner_id:owner,side}}/>}
  </Space>;
}
function Parties({base}:{base:Omit<Scope,'partner_id'>}){
  const [term,find]=useState('');
  const [page,step]=useState(0);
  const [party,choose]=useState<Partner>();
  const {data,error,loading}=useRead<Page<Partner>>({...base,action:'partners',term,offset:page*30});
  return <>
    <Space wrap>
      <Input.Search placeholder="伙伴代码或名称" maxLength={100} allowClear onSearch={v=>{find(v);step(0);choose(undefined)}}/>
      <Select aria-label="对账伙伴" placeholder="选择对账伙伴" loading={loading} style={{width:260}} value={party?.id}
        options={data?.rows.map(p=>({label:p.name+' · '+p.code,value:p.id}))} onChange={id=>choose(data?.rows.find(p=>p.id===id))}/>
      <Pager page={page} more={data?.more} step={v=>{step(v);choose(undefined)}}/>
    </Space>
    {error&&<Alert type="error" message={error}/>}
    {party&&<Book key={party.id} scope={{...base,partner_id:party.id}}/>}
  </>;
}
function Book({scope}:{scope:Scope}){
  const {can}=useSession();
  const [history,toggle]=useState(false);
  const [page,step]=useState(0);
  const [edit,configure]=useState(false);
  const [rule,select]=useState<Rule>();
  const [batch,inspect]=useState<Batch>();
  const [message,notify]=useState('');
  const query=useRead<Page<Batch&Rule>>({...scope,action:history?'batches':'rules',offset:page*30});
  const {data,error,loading}=query;
  function reset(){
    select(undefined);inspect(undefined);configure(false);notify('');
  }
  function change(b:boolean){
    reset();toggle(b);step(0);
  }
  function done(msg:string,toHistory:boolean){
    change(toHistory);notify(msg);
    if(history===toHistory&&!page)void query.reload();
  }
  return <>
    <Card size="small" title={history?'对账批次':'伙伴模板'} extra={<Space wrap>
      <Button onClick={()=>change(!history)}>{history?'返回模板':'批次历史'}</Button>
      {!history&&can('report.publish')&&<Button onClick={()=>{reset();configure(true)}}>新建对账模板</Button>}
      <Button onClick={()=>{reset();void query.reload()}}>刷新记录</Button>
    </Space>}>
      {message&&<Alert type="success" message={message}/>}
      {error&&<Alert type="error" message={error}/>}
      <List loading={loading} dataSource={data?.rows??[]} locale={{emptyText:history?'暂无对账批次':'暂无对账模板，请联系模板管理员。'}}
        renderItem={r=><List.Item><Space wrap>
          <strong>{r.title} · 第 {r.version} 版</strong>{r.actor} · {date(r.at)}
          {history?<>{r.filename} · {decision(r)}<Button onClick={()=>{reset();inspect(r)}}>查看对账</Button></>:<>
            {can('report.import')&&<Button onClick={()=>{reset();select(r)}}>导入对账单</Button>}
            {can('report.publish')&&<Button onClick={()=>{reset();select(r);configure(true)}}>查看及更新映射</Button>}
          </>}
        </Space></List.Item>}/>
      <Pager page={page} step={n=>{reset();step(n)}} more={data?.more}/>
    </Card>
    {batch&&<Details key={batch.batch_id} scope={scope} batch={batch} done={()=>done('已保存独立复核意见。',true)}/>}
    {edit?<RuleForm key={rule?.rule_id??0} scope={scope} rule={rule} done={()=>done('已发布对账模板。',false)}/>:
      rule&&<ImportForm key={rule.rule_id} rule={rule} scope={scope} done={()=>done('已导入，请交由其他复核人办理。',true)}/>}
  </>;
}
