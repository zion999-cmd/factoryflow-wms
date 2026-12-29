import { Button, Card, Input, InputNumber, Select, Space } from 'antd';
import { useEffect, useState } from 'react';
import { useSession } from '../../../app/session-context';
import { describeError } from '../../../api/errors';
import { connect, kinds, labels, options, ports, read, topics, type Data, type Fact, type Graph, type Step, type Topic } from './model';

type Entity={id:number;name:string;code:string};
const full={width:'100%'};
const title=(e:Entity)=>e.name===e.code?e.code:e.name+' · '+e.code;
function Choice({topic,source,value,role_id,change,caption}:{topic:Topic;source:string;role_id?:number;
  value?:number|string;change:(item?:Entity)=>void;caption:string}) {
  const {token}=useSession();
  const [q,search]=useState('');
  const [rows,setRows]=useState<Entity[]>([]);
  const [current,select]=useState<Entity>();
  const [more,next]=useState(false);
  const [limit,size]=useState(20);
  const [error,fail]=useState('');
  useEffect(()=>{
    const a=new AbortController();
    const load=(input:Record<string,unknown>)=>read<{rows:Entity[];more:boolean}>(token,topic,'flow_choices',{source,role_id,...input},a.signal);
    select(undefined);fail('');setRows([]);next(false);
    Promise.all([load({search:q,limit}),typeof value==='number'?load({selected_id:value}):undefined])
      .then(([page,item])=>{
        if(a.signal.aborted)return;
        setRows(page.rows);next(page.more);select(item?.rows[0]);
      }).catch(e=>{if (!a.signal.aborted)fail(describeError(e));});
    return ()=>a.abort();
  },[topic,token,source,role_id,q,value,limit]);
  const numeric=source==='role'||source==='person';
  const chosen=current??rows.find(e=>e.code===value);
  return <div>
    <Select showSearch allowClear={!!value} style={full} aria-label={caption} placeholder={caption}
      labelInValue filterOption={false} onSearch={v=>{search(v);size(20);}}
      value={value?{value,label:chosen?title(chosen):numeric?'岗位或人员待核对':value}:undefined}
      options={rows.map(r=>({value:numeric?r.id:r.code,label:title(r)}))}
      onChange={v=>{change(rows.find(r=>(numeric?r.id:r.code)===v?.value));search('');}}/>
    {more && <Button size="small" type="link" disabled={limit>=100} onClick={()=>size(limit+20)}>{limit>=100?'请按名称缩小范围':'加载更多'}</Button>}
    {error && <span role="alert">{error}</span>}
  </div>;
}

type Common={topic:Topic;data:Data};
export function Value({topic,data,field,value,change}:Common&{field:string;value?:Fact;change:(v:Fact)=>void}){
  const caption=labels[field]??'选择条件';
  if(field==='inspection')return <Select aria-label={caption} style={full} value={value===true?'yes':'no'}
    onChange={v=>change(v==='yes')} options={[{value:'yes',label:'需要检验'},{value:'no',label:'无需检验'}]}/>;
  if(field==='qty'||field==='weight_kg')return <Input aria-label={caption} inputMode="decimal" placeholder={caption} value={String(value??'')} onChange={e=>change(e.target.value)}/>;
  const choices=data.enums[field];
  if(choices)return <Select style={full} aria-label={caption} placeholder={caption} value={value||undefined} options={options(choices)} onChange={change}/>;
  return <Choice topic={topic} source={field} caption={caption} value={String(value??'')} change={e=>change(e?.code??'')}/>;
}

export function Inspector({data,topic,graph,n,edit,update,remove}:Common&{graph:Graph;n:Step;
  edit:(change:Partial<Step>)=>void;update:(g:Graph)=>void;remove:()=>void}) {
  const seats=n.seats??[];
  const c=n.condition;
  const fixed=n.kind==='start'||n.kind==='end';
  const isChoice=n.kind==='decision';
  const numeric=c?.field==='qty'||c?.field==='weight_kg';
  return <Card size="small" title={kinds[n.kind]+' · 节点设置'}
    extra={!fixed && <Button danger size="small" type="text" onClick={remove}>删除节点</Button>}>
    <Space direction="vertical" style={full}>
      <Input aria-label="节点名称" placeholder="节点名称" maxLength={80} value={n.title} onChange={e=>edit({title:e.target.value})}/>
      {isChoice && <Select style={full} aria-label="条件依据" placeholder="选择条件依据" options={options(data.fields)} value={c?.field}
        onChange={field=>edit({condition:{field,op:'eq',value:field==='inspection'?true:''}})}/>}
      {c && <>
        <Select aria-label="比较方式" style={full} value={c.op} options={options(numeric?['ge','gt','eq','lt','le']:['eq'])}
          onChange={op=>edit({condition:{...c,op}})}/>
        <Value key={c.field} topic={topic} data={data} field={c.field} value={c.value} change={value=>edit({condition:{...c,value}})}/>
        {c.field==='qty' && <Value topic={topic} data={data} field="unit" value={c.unit} change={unit=>edit({condition:{...c,unit:String(unit)}})}/>}
      </>}
      {n.seats && <>
        <Select aria-label="签核方式" style={full} value={n.join} onChange={join=>edit({join})}
          options={[{value:'all',label:'所有岗位分别处理'},{value:'any',label:'任一合格人员处理'}]}/>
        <InputNumber aria-label="提醒分钟数" style={full} precision={0} min={1} max={10080} addonAfter="分钟后提醒"
          value={n.minutes} onChange={v=>edit({minutes:v??undefined})}/>
        {seats.map((s,i)=><Card key={i} size="small" title={'岗位 '+(i+1)}
          extra={<Button type="text" danger onClick={()=>edit({seats:seats.filter((_,j)=>i!==j)})}>移除</Button>}>
          <Choice topic={topic} source="role" caption="处理岗位" value={s.role_id}
            change={e=>edit({seats:e?seats.map((x,j)=>i===j?{role_id:e.id}:x):seats.filter((_,j)=>i!==j)})}/>
          <Choice topic={topic} source="person" caption="不限定人员" value={s.person_id} role_id={s.role_id}
            change={e=>edit({seats:seats.map((x,j)=>i===j?{role_id:x.role_id,person_id:e?.id}:x)})}/>
          {s.person_id&&<Choice topic={topic} source="person" caption="超时接管人（可选）" value={s.backup_id} role_id={s.role_id}
            change={e=>edit({seats:seats.map((x,j)=>i===j?{...x,backup_id:e?.id}:x)})}/>}
        </Card>)}
        {seats.length<8 && <Choice key={seats.length} topic={topic} source="role" caption="添加处理岗位"
          change={e=>e&&edit({seats:[...seats,{role_id:e.id}]})}/>}
      </>}
      {['execute','suggest','wait'].includes(n.kind) && (topic==='receipt'?
        <Select style={full} aria-label="绑定业务" value={n.target} placeholder="选择业务"
          options={options(n.kind==='wait'?['inspected','stored','investigated']:['inspect','putaway','exception'])}
          onChange={target=>edit({target})}/>: <div>绑定事项 · {n.kind==='wait'?labels.consumed:topics[topic]}</div>)}
      {ports(n).map(port=><div key={port}>{labels[port]}
        <Select style={full} allowClear aria-label={labels[port]+'连接'} placeholder="连接到…"
          options={graph.nodes.filter(t=>t.id!==n.id&&t.kind!=='start').map((t,i)=>({value:t.id,label:(i+1)+' · '+t.title}))}
          value={graph.edges.find(e=>e.from===n.id&&e.port===port)?.to}
          onChange={to=>update(connect(graph,n.id,port,to))}/>
      </div>)}
    </Space>
  </Card>;
}
