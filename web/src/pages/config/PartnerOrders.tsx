import { Alert, Drawer, Space, Table } from 'antd';
import { useState } from 'react';
import { useSession } from '../../app/session-context';
import type { OrderPartner, PartnerRow } from '../../api/config';
import { StatusTag } from '../../components/StatusTag';
import { PartnerFact } from '../../components/console/PartnerPicker';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';

type Page = {rows:{id:number;order_no:string;state:string;partner:OrderPartner}[];total:number};

function Orders({partner,inbound}:{partner:PartnerRow;inbound:boolean}) {
  const [page,setPage]=useState(1);
  const {scope}=useSession();
  const {data,error,loading}=useCapabilityRead<Page>(
    inbound?'CAP-WEB-001':'CAP-WEB-002',
    {partner_id:partner.id,owner_id:scope.ownerId??undefined,warehouse_id:scope.warehouseId??undefined,
      offset:(page-1)*10,limit:10},
    result => inbound ? (result as {orders:Page}).orders : result as Page);
  return <section>
    <h4>{inbound?'入库单':'出库单'}{data && !loading && ' · '+data.total+' 张'}</h4>
    {error ? <Alert type="error" message={error}/> :
      <Table rowKey="id" size="small" dataSource={loading?[]:data?.rows} loading={loading}
        pagination={{pageSize:10,current:page,onChange:setPage,showSizeChanger:false,total:data?.total}}
        columns={[{title:'原单号',dataIndex:'order_no'},
          {title:'当前状态',dataIndex:'state',render:v=><StatusTag state={v} subject={inbound?'inbound':'outbound'}/>},
          {title:'制单时的伙伴',dataIndex:'partner',render:v=><PartnerFact value={v}/>}]} />}
  </section>;
}

export function PartnerOrders({partner,close}:{partner:PartnerRow;close:()=>void}) {
  const {session}=useSession();
  const inbound=session?.permissions.includes('inbound.read');
  const outbound=session?.permissions.includes('outbound.read');
  return <Drawer open title={partner.name+' · 关联原单'} onClose={close} width={660}>
    <Space direction="vertical" size="large" style={{width:'100%'}}>
      {inbound || outbound ? '仅列出当前仓库、货主范围内已明确关联且有权查看的单据。' : '查看原单需要入库或出库读取权限。'}
      {inbound && <Orders partner={partner} inbound/>}
      {outbound && <Orders partner={partner} inbound={false}/>}
    </Space>
  </Drawer>;
}
