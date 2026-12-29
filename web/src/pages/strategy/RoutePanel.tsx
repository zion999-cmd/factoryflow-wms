import { Alert, Button, Card, Input, Select, Space, Table } from 'antd';
import { useState } from 'react';
import { useSession } from '../../app/session-context';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { OperationForm } from '../../components/console/OperationForm';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';

const kinds = { receiving:'收货',putaway:'上架',picking:'拣货',packing:'包装',staging:'集货',shipping:'发运' };
type Zone = {id:number;code:string;active:boolean};
type Rule = {sku:string;version:number;enabled:boolean;putaway_zone?:Zone;pick_zone?:Zone};
type Site = {warehouse_id:number;owner_id:number};
type Station = {code:string;name:string;kind:keyof typeof kinds;active:boolean;
  distance?:{known:boolean;kind:string;distance_m:string;source:string}};
const required = {rules:[{required:true,message:'请填写此项'}]};
const zoneName = (zone?:Zone) => zone ? zone.code + (zone.active ? '' : '（不可用）') : '沿用原排序';

export function RoutePanel() {
  const {scope} = useSession();
  const [product, pick] = useState<number|null>(null);
  if (!scope.warehouseId || !scope.ownerId) return <Alert message="请先选择策略适用的仓库和货主。"/>;
  const site = {warehouse_id:scope.warehouseId,owner_id:scope.ownerId};
  return <Space direction="vertical" style={{width:'100%'}}>
    <Card size="small" title="按物料安排上架和销售拣选">
      <ObjectPicker kind="product" placeholder="选择路由物料" ownerId={site.owner_id} value={product} onChange={pick}/>
      <p>优先区不足时从其他合法区补足。拣选先核对效期、入库营业日与波次规则。上架不突破承重、容量和混放限制。</p>
      {product && <RuleEditor site={site} product={product} key={product}/>}
    </Card>
    <Stations site={site}/>
  </Space>;
}

import { StrategyOperation } from './StrategyOperation';
import { PolicyHistory } from './PolicyHistory';

function RuleEditor({site,product}:{site:Site;product:number}) {
  const {can} = useSession();
  const base = {...site,product_id:product};
  const query = useCapabilityRead<{route:Rule}>('CAP-RES-013',{...base,action:'route'});
  const rule = query.data?.route;
  if (!rule) return query.error ? <Alert type="error" message={query.error}/> : <p>正在读取路由…</p>;
  const command = {...base,action:'set_route',expected_version:rule.version};
  const state = !rule.version ? '未配置' : rule.enabled ? '已启用' : '已停用';
  return <>
    <p>{rule.sku} · {state} · 上架优先区 {zoneName(rule.putaway_zone)} · 拣选优先区 {zoneName(rule.pick_zone)}</p>
    <Space wrap>
      <Button onClick={query.reload}>刷新路由</Button>
      <PolicyHistory site={base}/>
      {can('strategy.manage') && <StrategyOperation key={rule.version} capabilityId="CAP-RES-015"
        buttonLabel="设置优先区" title="启用物料路由" base={{...command,enabled:true}}
        description={rule.sku+' · 保存会替换这两项设置。至少选择一项，清空的一项沿用原排序。'}
        fields={(['putaway_zone','pick_zone'] as const).map(name => ({
          name,label:name === 'pick_zone' ? '拣选优先区' : '上架优先区',initialValue:rule[name]?.id,
          render:() => <ObjectPicker kind="zone" warehouseId={site.warehouse_id} allowClear/>}))}
        payload={v => ({putaway_zone:v.putaway_zone || undefined,pick_zone:v.pick_zone || undefined})}
        onDone={query.reload}/>}
      {rule.enabled && can('strategy.manage') && <StrategyOperation capabilityId="CAP-RES-015"
        buttonLabel="停用物料路由" title="停用物料路由" fields={[]} base={{...command,enabled:false}}
        description={rule.sku+' · 保留配置，后续新任务使用原排序。'} onDone={query.reload}/>}
    </Space>
  </>;
}

function Stations({site}:{site:Site}) {
  const {can} = useSession();
  const [location,select] = useState<number|null>(null);
  const [search,find] = useState('');
  const [page,go] = useState(1);
  const query = useCapabilityRead<{rows:Station[];total:number;location:string|null}>('CAP-RES-013',{
    ...site,action:'stations',location_id:location || undefined,search,offset:(page-1)*8,limit:8});
  const from = query.data?.location;
  const edit = can('masterdata.write');
  return <Card size="small" title="仓库工位与距离">
    <Space wrap>
      <Input placeholder="按工位编码查询" allowClear maxLength={32} onChange={e => {find(e.target.value);go(1);}}/>
      <ObjectPicker kind="location" warehouseId={site.warehouse_id} placeholder="选择测距起点库位"
        value={location} allowClear onChange={v=>{select(v);go(1);}}/>
      <Button onClick={query.reload}>刷新工位</Button>
      {edit && <OperationForm capabilityId="CAP-RES-008" buttonLabel="新建工位" title="登记仓库工位"
        base={{warehouse_id:site.warehouse_id,action:'create_workstation'}}
        fields={[{name:'code',label:'工位编码',...required,render:()=> <Input maxLength={32}/>},
          {name:'name',label:'工位名称',...required,render:()=> <Input maxLength={120}/>},
          {name:'kind',label:'工位职能',...required,initialValue:'putaway',render:()=>
            <Select options={Object.entries(kinds).map(([value,label])=>({value,label}))}/>},
          {name:'at',label:'关联库位（可选）',render:()=> <ObjectPicker kind="location" warehouseId={site.warehouse_id}/>} ]}
        payload={({code,name,kind,at})=>({code,name,kind,location_ids:at ? [at]:[]})} onDone={query.reload}/>}
    </Space>
    <p>工位和单向距离由本仓各货主共用。距离评分取最近启用工位，未测量不计分。请先选起点再登记测量值。</p>
    {query.error && <Alert message={query.error} type="error"/>}
    <Table<Station> rowKey="code" size="small" loading={query.loading} dataSource={query.loading ? [] : query.data?.rows}
      pagination={{current:page,pageSize:8,onChange:go,total:query.data?.total,showSizeChanger:false}}
      columns={[{title:'工位',render:(_,r)=>r.code+' · '+r.name},{title:'职能',render:(_,r)=>kinds[r.kind]},
        {title:'状态',render:(_,r)=>r.active?'启用':'停用'},
        {title:from ? '从 '+from+' 出发' : '距离',render:(_,r)=>r.distance?.known ?
          (r.distance.kind==='travel'?'行走':'几何')+' '+r.distance.distance_m+' 米 · '+(r.distance.source || '来源未记录') :
          from ? '未知' : '未选起点'},
        {title:'操作',render:(_,r)=>edit && <Space wrap>
          {r.active && from && r.distance && <OperationForm key={from+JSON.stringify(r.distance)} capabilityId="CAP-RES-012"
            title="登记工位距离" buttonLabel="登记距离" description={from+' → '+r.code}
            base={{action:'set_distance',warehouse_id:site.warehouse_id,from_kind:'location',from_ref:from,
              to_kind:'workstation',to_ref:r.code,expected_distance:r.distance}}
            fields={[{name:'distance_kind',label:'距离口径',initialValue:'travel',render:()=> <Select
              options={[{value:'travel',label:'实际行走'},{value:'geometric',label:'几何距离'}]}/>},
              {name:'distance_m',label:'距离（米，最多三位小数）',...required},
              {name:'source',label:'测量依据',...required,render:()=> <Input maxLength={64}/>}]} onDone={query.reload}/>}
          <OperationForm key={String(r.active)} buttonLabel={r.active?'停用工位':'启用工位'} capabilityId="CAP-RES-008" title={r.active?'停用工位':'启用工位'}
            description={r.code+' · 工位状态影响后续距离评分。'}
            base={{warehouse_id:site.warehouse_id,action:'set_active',entity:'workstation',code:r.code,active:!r.active}}
            fields={[]} onDone={query.reload}/>
        </Space>}]}/>
  </Card>;
}
