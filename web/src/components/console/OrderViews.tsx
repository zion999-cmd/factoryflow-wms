import {Alert,Button,Checkbox,Drawer,Modal,Popover,Select,Space,Table,message} from 'antd';
import {useEffect,useRef,useState,type Key} from 'react';
import {useSession} from '../../app/session-context';
import {loadInbound,loadOutbound,type InboundOrderRow,type OutboundOrderRow} from '../../api/console';
import {describeError} from '../../api/errors';
import {csvCell} from '../../pages/reports/historyFacts';
import {documentLabel} from '../StatusTag';

type Direction='inbound'|'outbound';
type Row=InboundOrderRow|OutboundOrderRow;
export type OrderView={
  kind:Direction;
  choices:string[];
  statuses:string[];
  sort:string;
  update:(states:string[],sort:string)=>void;
  filters:Record<string,unknown>;
};
export const sorts=[
  {label:'最新创建在前',value:'latest'},{label:'最早创建在前',value:'oldest'},
  {label:'单号升序',value:'number'},{label:'单号降序',value:'reverse_number'}
];
type Preferences={sort:string;states:string[];hidden:string[]};
export function savedView(value:string,states:string[],optional:string[]):Preferences|null{
  try{
    const p=JSON.parse(value);
    if(!p||!sorts.some(x=>x.value===p.sort)||!Array.isArray(p.states)||!Array.isArray(p.hidden)
      ||!p.states.every((key:string)=>states.includes(key))||!p.hidden.every((name:string)=>optional.includes(name)))return null;
    return {sort:p.sort,states:p.states,hidden:p.hidden};
  }catch{return null}
}

type Columns={optional:string[];hidden:string[];hide:(values:string[])=>void};
export function ViewMenu({view,optional,hidden,hide}:Columns & {view?:OrderView}){
  const {session}=useSession();
  const [open,toggle]=useState(false);
  function preference(save:boolean){
    if(!session||!view)return;
    const key='ffwms.orderView.1.'+view.kind+'.'+session.principal_id;
    try{
      if(save){
        localStorage.setItem(key,JSON.stringify({sort:view.sort,states:view.statuses,hidden}));
        message.success('已保存状态、排序和可见列，不保存业务数据。');
      }else{
        const p=savedView(localStorage.getItem(key)??'',view.choices,optional);
        if(!p)return message.info('请先为本岗位保存视图。');
        hide(p.hidden);
        view.update(p.states,p.sort);
      }
      toggle(false);
    }catch{message.error('浏览器未允许保存视图，请检查本机存储设置。')}
  }
  return <Space wrap>
    {view&&<Select size="small" aria-label="单据排序" style={{width:140}} value={view.sort}
      options={sorts} onChange={sort=>view.update(view.statuses,sort)}/>}
    <Popover trigger="click" placement="bottomRight" open={open} onOpenChange={toggle}
      content={<div className="columnOptions">
        <strong>可见列</strong>
        {optional.map(name=><Checkbox key={name} checked={!hidden.includes(name)}
          onChange={e=>hide(e.target.checked?hidden.filter(k=>k!==name):[...hidden,name])}>{name}</Checkbox>)}
        <Button size="small" onClick={()=>hide([])}>显示全部列</Button>
        {view&&<><small>常用视图只保存此账号在本机的状态、排序和可见列。</small>
          <Space><Button size="small" onClick={()=>preference(true)}>保存视图</Button>
          <Button size="small" onClick={()=>preference(false)}>恢复视图</Button></Space></>}
      </div>}>
      <Button size="small">{view?'列与视图':'显示列'}</Button>
    </Popover>
  </Space>;
}

function quantities(items:{qty:string;uom:string}[]){
  return items.map(item=>item.qty+' '+item.uom).join('、')||'—';
}
function display(row:Row,kind:Direction){
  return {id:row.id,number:row.order_no,owner:row.owner_code??'—',state:documentLabel(row.state,kind),
    expected:quantities('expected_by_uom' in row?row.expected_by_uom:row.demand_by_uom),
    actual:quantities('received_by_uom' in row?row.received_by_uom:row.shipped_by_uom)};
}

export function Selection({view,ids,clear}:{view:OrderView;ids:Key[];clear:()=>void}){
  const {token,scope}=useSession();
  const [error,fail]=useState('');
  const [busy,loading]=useState(false);
  const [rows,preview]=useState<ReturnType<typeof display>[]>([]);
  const [prompt,confirm]=useState(false);
  const current=useRef(0);
  useEffect(()=>{const generation=current;return()=>{generation.current++}},[]);
  const labels={number:'单号',owner:'货主',state:'状态',expected:'计划数量',actual:view.kind==='inbound'?'实收数量':'已发数量'};
  async function read(download=false){
    if(!token||busy)return;
    const ticket=++current.current;
    loading(true);fail('');confirm(false);
    try{
      const result=[];
      for(const id of ids){
        const filter={...view.filters,owner_id:scope.ownerId,warehouse_id:scope.warehouseId,limit:1,offset:0};
        const page=view.kind==='inbound'
          ?(await loadInbound(token,{...filter,inbound_order_id:id,queue_limit:1})).orders
          :await loadOutbound(token,{...filter,order_id:id});
        if(ticket!==current.current)return;
        const row=page.rows[0];
        if(page.total!==1||row?.id!==id||!row)throw new Error('原单或权限发生变化，请刷新后重新选择。');
        result.push(display(row,view.kind));
      }
      preview(result);
      if(!download)return;
      if(JSON.stringify(rows)!==JSON.stringify(result)){
        fail('数据已经变化，已刷新预览。请重新核对后导出。');return;
      }
      const lines=[Object.values(labels),...result.map(r=>[r.number,r.owner,r.state,r.expected,r.actual])];
      const blob=new Blob(['\ufeff'+lines.map(fields=>fields.map(csvCell).join(',')).join('\r\n')],{type:'text/csv;charset=utf-8'});
      const a=document.createElement('a');a.href=URL.createObjectURL(blob);
      a.download=(view.kind==='inbound'?'入库':'出库')+'单据核对.csv';a.click();URL.revokeObjectURL(a.href);
    }catch(e){
      preview([]);fail('无法完整回读所选单据，未导出。'+describeError(e));
    }finally{if(ticket===current.current)loading(false)}
  }
  return <>
    <Space wrap>
      <Button size="small" onClick={()=>void read()} loading={busy}>跨页核对（{ids.length}）</Button>
      <Button size="small" onClick={clear}>清空选择</Button>
      <small>最多 20 单，逐单按当前权限核实</small>
    </Space>
    {error&&!rows.length&&<Alert type="error" message={error}/>}
    <Drawer title="逐单核对" width={850} open={!!rows.length} onClose={()=>{current.current++;preview([]);loading(false);fail('')}}>
      <p>按当前仓主与筛选逐单读取，共 {rows.length} 单。不同单位分别展示，不合并数量。</p>
      {error&&<Alert type="warning" message={error}/>}
      <Table dataSource={rows} columns={Object.entries(labels).map(([dataIndex,title])=>({dataIndex,title,key:dataIndex}))}
        size="small" rowKey="id" scroll={{x:'max-content'}} pagination={false}/>
      <Button type="primary" loading={busy} onClick={()=>confirm(true)}>导出核对表</Button>
      <Modal open={prompt} title="确认导出所选单据" okText="核实并下载" onCancel={()=>confirm(false)} onOk={()=>void read(true)}>
        再次读取 {ids.length} 单的状态及数量。若业务范围或核对结果变化，将停止导出。文件仅供核对。
      </Modal>
    </Drawer>
  </>;
}
