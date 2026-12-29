import { useState } from 'react';
import { Link } from 'react-router-dom';
import { Button,Drawer,Input,List,Space,Typography } from 'antd';
import { useSession } from '../../../app/session-context';
import type { Dataset } from './definition';

const groups:Record<string,string[]>={
  '库存与历史':['balance','position','flow','sku'],
  '库位、容器与载具':['containers','carrier','carrier_pool'],
  '收货、质量与退回':['inbound','receipt','quality','supplier','customer'],
  '出货与履约':['outbound','by_customer','dock'],
  '生产物流':['production','materials','consume','returns'],
  '库内作业':['task_lines','transfers','kits','vas'],
  '盘点与异常':['count_progress','accuracy','adjustments','loss'],
  '岗位与审批':['tasks','review'],
  '集成与同步':['exchange_production','exchange_supply','exchange_snapshot','exchange_device'],
};
export function Directory({sets,choose,visit}:{sets:Dataset[];choose:(key:string)=>void;visit:(tab:string)=>void}){
  const [open,show]=useState(false);
  const [term,search]=useState('');
  const {can,canAll}=useSession();
  function tab(name:string){show(false);visit(name)}
  return <>
    <Button onClick={()=>show(true)}>标准报表目录</Button>
    <Drawer title="标准报表目录" width={700} open={open} onClose={()=>show(false)}>
      <Typography.Title level={5}>专项查询与业务处理</Typography.Title>
      <Space wrap size="middle">
        <Button onClick={()=>tab('balance')}>可分配量与限制</Button>
        <Button onClick={()=>tab('history')}>收发存、批次与效期</Button>
        <Button onClick={()=>tab('events')}>事件与交接凭据</Button>
        {can('designer.read')&&<Button onClick={()=>tab('capacity')}>空间与利用率</Button>}
        {canAll(['task.read','inbound.read','production.read','outbound.read'])&&
          <Button onClick={()=>tab('supply')}>供需、缺料与齐套</Button>}
        <Link to="/inbound/inspection">待检与处置</Link>
        {can('task.read')&&<Link to="/inbound/putaway">待上架</Link>}
        {can('outbound.read')&&<Link to="/outbound?view=fulfilment">订单分配、未交与积压</Link>}
      </Space>
      <Typography.Title level={5}>可设计报表 · {sets.length} 个可见主题</Typography.Title>
      <Input.Search placeholder="搜索报表、业务口径或指标" value={term} allowClear onChange={e=>search(e.target.value)}/>
      {Object.entries(groups).map(([section,keys])=>{
        const items=sets.filter(d=>keys.includes(d.topic)&&[section,d.title,d.source,d.formula,...Object.values(d.labels)]
          .some(label=>label.includes(term.trim())));
        if(!items.length)return null;
        return <List key={section} header={<Typography.Text strong>{section}</Typography.Text>} dataSource={items} renderItem={d=>
          <List.Item actions={[<Button key="go" onClick={()=>{choose(d.topic);show(false)}}>选择{d.title}</Button>]}>
            <List.Item.Meta title={d.source+' · '+d.date} description={d.formula}/>
          </List.Item>}/>;
      })}
    </Drawer>
  </>;
}
