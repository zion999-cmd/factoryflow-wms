import { Alert,Button,Card,Collapse,DatePicker,Form,Input,Select,Space,Switch,Typography } from 'antd';
import { MinusCircleOutlined, PlusOutlined } from '@ant-design/icons';
import { useState } from 'react';
import dayjs,{type Dayjs} from 'dayjs';
import { useSession } from '../../../app/session-context';
import { useCapabilityRead } from '../../../components/console/useCapabilityRead';
import { ObjectPicker } from '../../../components/console/ObjectPicker';
import { headings,preset,queryKey,type Input as Query,type Spec,type Dataset,type View } from './definition';
import { Directory } from './Directory';
import { Library } from './Library';
import { Results } from './Results';

const views:Record<View,string>={detail:'明细表',summary:'分组汇总',pivot:'交叉表',bar:'柱状图',line:'趋势线'};
const ops={is:'等于',contains:'包含',gte:'至少',lte:'至多',empty:'为空'};
const options=(items:Record<string,string>)=>Object.entries(items).map(([value,label])=>({value,label}));

export function Designer({visit}:{visit:(tab:string)=>void}){
  const {scope}=useSession();
  const [owner,select]=useState(scope.ownerId);
  if(!scope.warehouseId)return <Alert type="info" message="请先选择报表仓库。"/>;
  return <Space direction="vertical" size={16} style={{width:'100%'}}>
    <ObjectPicker kind="owner" value={owner} disabled={!!scope.ownerId} placeholder="选择报表货主" onChange={select} style={{width:240}}/>
    {owner&&<Catalog visit={visit} key={owner} wh={scope.warehouseId} owner={owner}/>}
  </Space>;
}

function Catalog({wh,owner,visit}:{wh:number;owner:number;visit:(tab:string)=>void}){
  const {canAll}=useSession();
  const [topic,choose]=useState('balance');
  const {error,data,loading}=useCapabilityRead<{datasets:Dataset[]}>(queryKey,{action:"catalog",warehouse_id:wh,owner_id:owner});
  if(error)return <Alert type="error" message={error}/>;
  const sets=data?.datasets.filter(d=>canAll(d.permissions))??[];
  const d=sets.find(item=>item.topic===topic);
  return <>
    <Space wrap><Directory sets={sets} choose={choose} visit={visit}/><Typography.Text strong>标准数据集</Typography.Text>
      <Select loading={loading} aria-label="标准数据集" style={{width:260}} showSearch optionFilterProp="label" value={topic} onChange={choose}
        options={sets.map(b=>({value:b.topic,label:b.title}))}/>
    </Space>
    {d&&<DesignForm key={topic} wh={wh} owner={owner} d={d}/>}
  </>;
}

function DesignForm({wh,owner,d}:{wh:number;owner:number;d:Dataset}){
  const [s,change]=useState(()=>preset(d));
  const [range,setRange]=useState<[Dayjs,Dayjs]|null>(()=>[dayjs().subtract(30,'day').startOf('day'),dayjs()]);
  const [run,execute]=useState<{input:Query;revision:number}>();
  const detail=s.view==='detail';
  const choices=(keys:string[])=>keys.map(value=>({value,label:d.labels[value]}));
  const cols=Object.keys(d.labels).filter(k=>k!=='records'&&k!=='unit');
  const patch=(next:Partial<Spec>)=>{
    const updated={...s,...next};
    const visible=headings(updated);
    if(updated.sort&&!visible.includes(updated.sort))delete updated.sort;
    updated.aliases=Object.fromEntries(Object.entries(updated.aliases).filter(([k,v])=>visible.includes(k)&&v!==''));
    change(updated);execute(undefined);
  };
  const period=d.topic!=='balance';
  function submit(){
    const input={warehouse_id:wh,owner_id:owner,design:s,...(period&&range?{since:range[0].toISOString(),until:range[1].toISOString()}:{})};
    execute(last=>({input,revision:(last?.revision??0)+1}));
  }
  return <Space direction="vertical" size={14} style={{width:'100%'}}>
    <Card size="small" title={d.title} extra={<Typography.Text type="secondary">{d.source}</Typography.Text>}>
      <Typography.Paragraph>{d.date} · {d.formula}</Typography.Paragraph>
      <Form layout="vertical" onFinish={submit}>
        <Space wrap align="start">
          <Form.Item label="展示方式"><Select aria-label="展示方式" value={s.view} style={{width:146}} options={options(views)}
            onChange={v=>patch({...preset(d,v),sort:undefined,descending:false,filters:s.filters})}/></Form.Item>
          {period&&<Form.Item label="统计区间（本地时间，不含截止）"><DatePicker.RangePicker showTime value={range}
            onChange={v=>{setRange(v?.[0]&&v[1]?[v[0],v[1]]:null);execute(undefined)}}/></Form.Item>}
          {!detail&&<Form.Item label="分组维度（自动保留单位）"><Select aria-label="分组维度" mode="multiple" optionFilterProp="label" style={{minWidth:250}} value={s.groups}
            maxCount={s.view==='summary'?3:s.view==='pivot'?2:1} options={choices(d.dimensions)} onChange={groups=>patch({groups})}/></Form.Item>}
        </Space>
        <Form.Item label={detail?'显示列（按选择顺序）':'汇总指标'}>
          <Select mode="multiple" aria-label="报表列" allowClear optionFilterProp="label" maxCount={detail||s.view==='summary'?28:1}
            options={choices(detail?cols:d.measures)} value={s.columns} onChange={columns=>patch({columns})}/>
        </Form.Item>
        <Space wrap>
          <Select aria-label="排序字段" placeholder="排序字段" allowClear value={s.sort} style={{width:175}} options={choices(headings(s))} onChange={sort=>patch({sort})}/>
          <Switch checkedChildren="降序" unCheckedChildren="升序" checked={!!s.descending} onChange={descending=>patch({descending})}/>
          <Button disabled={s.filters.length>=10} icon={<PlusOutlined/>} onClick={()=>patch({filters:[...s.filters,{field:cols[0]!,op:'contains',value:''}]})}>添加条件</Button>
          <Button type="primary" htmlType="submit" disabled={!s.columns.length||(period&&!range)}>运行报表</Button>
        </Space>
        {s.filters.map((f,i)=>{
          const update=(key:string,value:string)=>patch({filters:s.filters.map((r,j)=>i===j?{...r,[key]:value}:r)});
          return <div key={i} style={{marginTop:10}}><Space wrap>
            <Select aria-label="筛选字段" style={{width:190}} value={f.field} options={choices([...cols,'unit'])} onChange={v=>update('field',v)}/>
            <Select aria-label="筛选方式" style={{width:120}} value={f.op} options={options(ops)} onChange={v=>update('op',v)}/>
            {f.op!=='empty'&&<Input placeholder="原始值或数字" maxLength={160} value={f.value} onChange={e=>update('value',e.target.value)}/>}
            <Button icon={<MinusCircleOutlined/>} aria-label="移除条件" onClick={()=>patch({filters:s.filters.filter((_,j)=>j!==i)})}/>
          </Space></div>;
        })}
        <Collapse ghost items={[{key:'aliases',label:'自定义列名',children:<Space wrap>
          {headings(s).map(k=><Form.Item key={k} label={d.labels[k]}><Input aria-label={'重命名'+d.labels[k]} value={s.aliases[k]} maxLength={42}
            onChange={e=>patch({aliases:{...s.aliases,[k]:e.target.value}})}/></Form.Item>)}
        </Space>}]}/>
      </Form>
    </Card>
    <Library base={{warehouse_id:wh,owner_id:owner,topic:d.topic}} spec={s}
      load={(next,days)=>{change(next);const end=dayjs();setRange([end.subtract(days,'day'),end]);execute(undefined)}}/>
    {run&&<Results key={run.revision} input={run.input}/>}
  </Space>;
}
