import { Alert, Button, Drawer, Space, Table, Tabs, Tag } from 'antd';
import { useState } from 'react';
import { useSession } from '../../app/session-context';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { StatusTag } from '../../components/StatusTag';

type Site = { warehouse_id:number;owner_id:number;product_id?:number };
type Policy = {version:number|null; enabled:boolean; weights?:Record<string,number>;
  putaway_zone?:{code:string}|null;pick_zone?:{code:string}|null};
type Decision = { at:string; state:string|null; basis:{
  previous?:Policy; scoring?:Policy;route?:{version:number;zone:string}};
  result:Policy & {number?:string;line?:number;location?:string;qty?:string;uom?:string} };
const names:Record<string,string>={route_history:'路由发布',score_history:'评分发布',
  putaway_references:'上架任务',allocation_references:'出库分配'};

function Version({policy,labels}:{policy?:Policy;labels?:Record<string,string>}) {
  if(!policy?.version)return <>未配置</>;
  return <div>第 {policy.version} 版 · {policy.enabled?'启用':'停用'}
    {policy.weights?<div>{Object.entries(policy.weights).map(([k,w])=>
      <Tag key={k}>{labels?.[k]??k} {w}</Tag>)}</div>
    :<div>上架 {policy.putaway_zone?.code??'无'} · 拣选 {policy.pick_zone?.code??'无'}</div>}
  </div>;
}

function Entries({action,site,labels}:{action:string;site:Site;labels?:Record<string,string>}) {
  const [page,setPage]=useState(1);
  const {data,loading,error,reload}=useCapabilityRead<{rows:Decision[];total:number}>('CAP-RES-013',
    {...site,action,limit:10,offset:(page-1)*10});
  const uses=action.endsWith('_references');
  return <>
    <Space><Button onClick={()=>void reload()}>重新读取</Button>
      {data&&!loading&&<span>共 {data.total} 条</span>}</Space>
    {error?<Alert type="error" message={error}/>:<Table<Decision> size="small" loading={loading}
      dataSource={loading?[]:data?.rows} rowKey={r=>r.at+'-'+(r.result.version??r.result.number)+'-'+r.result.line}
      pagination={{current:page,total:data?.total,pageSize:10,showSizeChanger:false,onChange:setPage}}
      columns={[
        {title:'记录时间',dataIndex:'at',width:135,render:v=>new Date(v).toLocaleString()},
        {title:uses?'业务与当前状态':'原配置',render:(_,r)=>uses?
          <div>{r.result.number} · 行 {r.result.line}<br/><StatusTag state={r.state}
            subject={action==='allocation_references'?'outbound':undefined}/></div>
          :<Version policy={r.basis.previous} labels={labels}/>},
        {title:uses?'当时依据与实际结果':'发布配置',render:(_,r)=>uses?<div>
          {r.basis.route&&<div>路由第 {r.basis.route.version} 版 · 优先区 {r.basis.route.zone}</div>}
          {r.basis.scoring?.enabled&&<div>上架评分第 {r.basis.scoring.version} 版</div>}
          {r.result.location?'建议库位 '+r.result.location:'已分配 '+r.result.qty+' '+r.result.uom}
        </div>:<Version policy={r.result} labels={labels}/>},
      ]}/>}
  </>;
}

export function PolicyHistory({site,labels}:{site:Site;labels?:Record<string,string>}) {
  const {can}=useSession();
  const [open,setOpen]=useState(false);
  const actions=site.product_id?['route_history',...(can('task.read')?['putaway_references']:[]),
    ...(can('outbound.read')?['allocation_references']:[])]:['score_history'];
  return <>
    <Button onClick={()=>setOpen(true)}>{site.product_id?'路由版本与引用':'评分版本'}</Button>
    <Drawer open={open} onClose={()=>setOpen(false)} title="策略变更与使用记录" width={750} destroyOnClose>
      <p>只列出有版本依据的记录。修改策略仅影响后续计算。优先区参与排序，实际结果还受库存资格、库位限制和效期约束。</p>
      <Tabs items={actions.map(action=>({key:action,label:names[action],
        children:<Entries key={action} action={action} site={site} labels={labels}/>}))}/>
    </Drawer>
  </>;
}
