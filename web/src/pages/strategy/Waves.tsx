import { Alert, Button, Card, Checkbox, Input, InputNumber, Space, Table, Tag } from 'antd';
import { useState } from 'react';
import { useSession } from '../../app/session-context';
import { StatusTag } from '../../components/StatusTag';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { OperationForm } from '../../components/console/OperationForm';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';

type Wave = { id:number; wave_no:string; owner:string; owner_id:number; state:string };
type Member = { order_id:number; order_no:string; state:string; removed_at:string|null };
type Work = { task_no:string; line_no:number; zone?:string; location:string; qty:string; uom:string; order_id:number };
type Detail = Wave & {
  members:Member[];
  progress:{ can_split:boolean; attribution_unknown:boolean; orders:number; progress:number|null; complete:boolean;
    tasks:{ id:number; number:string; state:string }[] };
  zones:Work[];
};
const read = 'CAP-OUT-022';
const command = 'CAP-OUT-014';
const required = [{required:true,message:'请填写此项'}];
const state = (v:string) => <StatusTag state={v}/>;

export function WavePanel() {
  const {scope, canAll} = useSession();
  const [query, change] = useState('');
  const [page, go] = useState(1);
  const [open, filter] = useState(false);
  const [active, select] = useState<number>();
  const wh = scope.warehouseId;
  const site = {warehouse_id:wh, owner_id:scope.ownerId ?? undefined};
  const allowed = canAll(['outbound.read','task.read']);
  const manage = canAll(['outbound.write','outbound.read']);
  const list = useCapabilityRead<{rows:Wave[]; total:number}>(read, wh && allowed ?
    {...site, search:query.trim(), limit:6, offset:(page-1)*6, open_only:open} : null);
  const detail = useCapabilityRead<{rows:Detail[]}>(read, wh && active && allowed ?
    {...site, wave_id:active} : null);
  if (!wh || !allowed) return <Alert message="请先选择仓库，核对出库查询及任务查询权限。"/>;
  const current = detail.data?.rows.find(x => x.id===active);
  const owner = current?.owner_id ?? scope.ownerId;
  function created(value:unknown) {
    select((value as {wave:Wave}).wave.id);
    go(1);
    change('');
    void list.reload();
  }
  function update() { void list.reload(); void detail.reload(); }
  return <Space direction="vertical" style={{width:'100%'}}>
    <Card size="small" title="波次生成与分区拣选">
      <Space wrap>
        <Input placeholder="波次号" value={query} maxLength={64} allowClear
          onChange={e => { change(e.target.value); go(1); }} />
        <Checkbox checked={open} onChange={e => {filter(e.target.checked); go(1);}}>仅在办</Checkbox>
        <Button onClick={update}>刷新波次</Button>
        {manage && <OperationForm capabilityId={command} title="创建波次" buttonLabel="创建波次"
          buttonProps={{type:'primary'}} base={{action:'create',warehouse_id:wh}}
          fields={[{name:'wave_no',label:'波次号',rules:required},
            {name:'owner_id',label:'货主',initialValue:scope.ownerId ?? undefined,rules:required,
              render:() => <ObjectPicker kind="owner" disabled={!!scope.ownerId}/>}]} onDone={created}/>}
        {manage && <OperationForm key={owner} capabilityId={command} title="自动分组" buttonLabel="自动分组"
          base={{action:'auto_group', warehouse_id:wh}}
          description="先排除其他在办波次、已预占和已派工的需求，再按建单顺序选取。指定库区只选该区已有分配的单。无符合订单时保留空计划。"
          fields={[{name:'wave_no',label:'新波次号',rules:required},
            {name:'owner_id',label:'货主',initialValue:owner ?? undefined,rules:required,
              render:() => <ObjectPicker kind="owner" disabled={!!scope.ownerId}/>},
            {name:'limit',label:'最多单数',initialValue:20,rules:required,
              render:() => <InputNumber min={1} max={200} precision={0}/>},
            {name:'zone',label:'已分配库区',render:() => <ObjectPicker kind="zone" warehouseId={wh} allowClear/>}]}
          payload={v => ({wave_no:v.wave_no, owner_id:v.owner_id,params:{limit:v.limit,zone_ids:v.zone?[v.zone]:[]}})}
          onDone={created}/>}
      </Space>
      {list.error && <Alert message={list.error} type="error"/>}
      <Table size="small" rowKey="id" loading={list.loading} dataSource={list.data?.rows}
        pagination={{current:page,total:list.data?.total,pageSize:6,onChange:go,showSizeChanger:false}}
        columns={[{title:'波次号',dataIndex:'wave_no',render:(v:string,r:Wave) =>
          <Button type="link" onClick={() => select(r.id)}>{v}</Button>},
          {title:'货主',dataIndex:'owner'},{title:'状态',dataIndex:'state',render:state}]}/>
    </Card>
    {detail.error && <Alert message={detail.error} type="error"/>}
    {current && <WaveWork key={current.id} wave={current} wh={wh} refresh={update} manage={manage}/>}
  </Space>;
}

function WaveWork({wave, wh, refresh, manage}:{wave:Detail; wh:number; refresh:()=>void; manage:boolean}) {
  const {canAll,can} = useSession();
  const draft = ['draft','planned'].includes(wave.state);
  const released = ['released','picking'].includes(wave.state);
  const props = {capabilityId:command,onDone:refresh};
  const base = (action:string) => ({action,wave_id:wave.id});
  const progress = wave.progress;
  const done = wave.members.every(m => m.removed_at || ['shipped','cancelled','closed'].includes(m.state));
  const orders = new Map(wave.members.map(m => [m.order_id,m.order_no]));
  return <Card size="small" title={<Space wrap><Tag color="blue">当前波次 {wave.wave_no}</Tag>
    {wave.owner}{state(wave.state)}</Space>}>
    {progress.attribution_unknown && <Alert type="warning" message="缺少原派工回执，无法确认任务归属。请按原单核实，暂不能整波撤销或关闭。"/>}
    <p>{progress.orders ? '有效需求 ' + progress.orders + ' 单' : draft ? '尚无有效需求，请加入需求单后再释放。' : '无在组需求'}
      {' · '}{progress.progress===null?'暂无拣货行':'拣货行过账率 '+Number((progress.progress*100).toFixed(2))+'%'}</p>
    {manage && <Space wrap>
      {draft && <OperationForm {...props} base={base('add_orders')} title="加入需求单" buttonLabel="加入需求单"
        fields={[{name:'order_id',label:'需求单',rules:required,render:() =>
          <ObjectPicker kind="outbound" warehouseId={wh} ownerId={wave.owner_id}/>}]}
        payload={v => ({order_ids:[v.order_id]})}/>}
      {draft && progress.orders>0 && canAll(['outbound.allocate','outbound.reserve','task.write']) &&
        <OperationForm {...props} base={base('release')} title="释放波次" buttonLabel="释放"
          description="为整波订单分配、预占并生成拣货任务。请核实下列订单及暂存库位。"
          fields={[{name:'staging_location_id',label:'暂存库位',rules:required,
            render:() => <ObjectPicker kind="location" warehouseId={wh}/>}]} />}
      {released && progress.can_split && can('task.write') && <OperationForm {...props} base={base('generate_zone_tasks')}
        title="生成分区任务" buttonLabel="生成分区任务" fields={[]}/>}
      {released && progress.complete && done && <OperationForm {...props} base={base('close')}
        title="关闭波次" buttonLabel="关闭波次" fields={[]}/>}
      {(draft||released) && !progress.attribution_unknown && canAll(['outbound.cancel','outbound.reserve','task.write']) &&
        <OperationForm {...props} base={base('cancel')} title="取消波次" buttonLabel="取消波次"
          buttonProps={{danger:true}} description="取消本波未过账派工并释放对应预占。已过账实物保持原状。"
          fields={[{name:'reason',label:'取消原因',rules:required}]}/>}
    </Space>}
    <Table size="small" rowKey="order_id" dataSource={wave.members} columns={[
      {title:'需求单',dataIndex:'order_no'}, {title:'当前单据状态',dataIndex:'state',render:state},
      {title:'成员记录',render:(_,m:Member) => m.removed_at ? '已移出 '+new Date(m.removed_at).toLocaleString() :
        draft && manage ? <OperationForm {...props} title="移出需求单" buttonLabel="移出需求单"
          description={m.order_no} fields={[]} base={{...base('remove_order'),order_id:m.order_id}}/> : '在组'}]}/>
    {progress.tasks.length>0 && <Table size="small" rowKey="id" dataSource={progress.tasks}
      columns={[{title:'实际派工',dataIndex:'number'},{title:'任务状态',dataIndex:'state',render:state}]}/>}
    {wave.zones.length>0 && <Table size="small" rowKey={r=>r.task_no+'-'+r.line_no} dataSource={wave.zones}
      columns={[{title:'在办任务',dataIndex:'task_no'},{title:'需求单',dataIndex:'order_id',render:id=>orders.get(id)},
        {title:'库区',dataIndex:'zone'},{title:'拣货位',dataIndex:'location'},
        {title:'计划数量',render:(_,r:Work) => r.qty+' '+r.uom}]}/>}
  </Card>;
}
