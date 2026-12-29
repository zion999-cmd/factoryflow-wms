import { Alert, Button, Drawer, Pagination, Space, Table, Tag } from 'antd';
import { useState } from 'react';
import type { DefinitionItemRow } from '../../api/config';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';

type Revision=Pick<DefinitionItemRow,'version'|'name'|'active'|'description'|'sort_order'>&{
  operation:string; recorded_at:string;
};
type List<T>={rows:T[];total:number};
type Detail={item:DefinitionItemRow; history:List<Revision>;
  partners?:List<{code:string;name:string;active:boolean;classification:{version:number}}>;
  products?:List<{sku:string;name:string}>;locations?:List<{warehouse:string;code:string;active:boolean}>};
const ops:Record<string,string>={baseline:'升级时留存',create:'创建',update:'修改',disable:'停用',enable:'启用'};
const size=10;

export function DefinitionHistory({row,close}:{row:DefinitionItemRow;close:()=>void}) {
  const [page,setPage]=useState(1);
  const {data,error,loading}=useCapabilityRead<Detail>('CAP-CFG-001',{
    action:'describe',group:row.group,code:row.code,offset:(page-1)*size,limit:size,
  });
  const count=Math.max(data?.partners?.total??0,data?.history.total??0,data?.products?.total??0,data?.locations?.total??0);
  return <Drawer open width={640} title={row.name+' · '+row.code} onClose={close} loading={loading}>
    {error&&<Alert type="error" message={error}/>}
    {data&&<Space direction="vertical" size={14} style={{width:'100%'}}>
      <Alert type="info" message={'当前版本 '+data.item.version+' · '+(data.item.active?'启用':'停用')}
        description="只显示可核实的版本。升级留存时间不代表旧版本的发布时间。停用保留既有引用。"/>
      {data.partners&&<section><strong>本账号范围内当前引用 · {data.partners.total} 个伙伴</strong>
        {data.partners.rows.map(r=><div key={r.code}>{r.code} · {r.name} · 引用第 {r.classification.version} 版 · {r.active?'启用':'停用'}</div>)}
      </section>}
      {data.products&&<section><strong>本账号范围内当前引用 · {data.products.total} 个物料，{data.locations?.total} 条库位限制</strong>
        {data.products.rows.map(r=><div key={r.sku}>{r.sku} · {r.name}</div>)}
        {data.locations?.rows.map(r=><div key={r.warehouse+':'+r.code}>{r.warehouse} / {r.code} · {r.active?'生效':'停用'}</div>)}
      </section>}
      {row.group.startsWith('reason.')&&<Usage key={row.group+':'+row.code} row={row}/>}
      <Table rowKey="version" size="small" pagination={false} dataSource={data.history.rows} columns={[
        {title:'版本',dataIndex:'version',width:55},
        {title:'变更',render:(_,r)=><>{ops[r.operation]}<div>{new Date(r.recorded_at).toLocaleString()}</div></>},
        {title:'当时定义',render:(_,r)=><>{r.name} <Tag>{r.active?'启用':'停用'}</Tag><div>{r.description}</div></>},
      ]}/>
      <Pagination current={page} hideOnSinglePage showSizeChanger={false} total={count} pageSize={size} onChange={setPage}/>
    </Space>}
  </Drawer>;
}


function Usage({row}:{row:DefinitionItemRow}) {
  const [page,setPage]=useState(0);
  const {data,error,loading}=useCapabilityRead<List<{name:string;at:string;version:number}>>(
    'CAP-CFG-001',page?{action:'my_uses',group:row.group,code:row.code,offset:(page-1)*size,limit:size}:null);
  return <section>
    <Button size="small" loading={loading} onClick={()=>setPage(page?0:1)}>
      {page?'收起记录':'查看本人使用记录'}
    </Button>
    {page>0&&error&&<Alert type="warning" message={error}
      description="仅限本人在原授权范围内核实，需持有办理该业务的权限。"/>}
    {page>0&&data&&<div>
      <strong>本人在当前授权范围内使用 {data.total} 次</strong>
      {data.rows.map((r,i)=><div key={i}>{new Date(r.at).toLocaleString()} · {r.name} · 版本 {r.version}</div>)}
      <Pagination current={page} hideOnSinglePage showSizeChanger={false} total={data.total}
        pageSize={size} onChange={setPage}/>
    </div>}
  </section>;
}
