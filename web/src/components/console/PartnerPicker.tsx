import { Alert, Button, Form, Input, Modal, Space, Table, Typography } from 'antd';
import { useState } from 'react';
import type { OrderPartner, PartnerRow } from '../../api/config';
import { useCapabilityRead } from './useCapabilityRead';

export function PartnerFact({value}:{value?:OrderPartner|null}) {
  if (!value) return <>—</>;
  return <div>{value.role==='CUSTOMER'?'客户':'供应商'} · {value.name}
    <br/><Typography.Text type="secondary">{value.code} · 版本 {value.version}
      {value.classification && ' · '+value.classification.name+'（第'+value.classification.version+'版）'}
    </Typography.Text></div>;
}

type Selection = Pick<PartnerRow,'id'|'version'> & {owner:number};
type Props = {role:OrderPartner['role'];value?:Selection;onChange?:(value?:Selection)=>void};

export function PartnerPicker(props:Props) {
  const form = Form.useFormInstance();
  const owner = Number(Form.useWatch('owner_id',form));
  return <Lookup key={owner} {...props} owner={owner}/>;
}

function Lookup({role,value,onChange,owner}:Props & {owner:number}) {
  const [open,setOpen]=useState(false);
  const [page,setPage]=useState(1);
  const [search,setSearch]=useState('');
  const title=role==='CUSTOMER'?'客户':'供应商';
  const current=value && owner===value.owner ? value : undefined;
  const list=useCapabilityRead<{rows: PartnerRow[];total:number}>('CAP-CFG-003',
    open && owner ? {entity:'partner',action:'list',roles:[role],active:true,owner_id:owner,
      search:search||undefined,offset:(page-1)*10,limit:10}:null);
  const detail=useCapabilityRead<{row:PartnerRow}>('CAP-CFG-003',current
    ? {entity:'partner',action:'describe',id:current.id} : null);
  const row=detail.data?.row;
  return <Space direction="vertical">
    {current && (detail.error ? <Alert type="error" message={detail.error}/> :
      !row || row.id!==current.id ? '正在读取伙伴…' :
        row.version!==current.version || !row.active || !row.roles.includes(role) || !row.owner_ids.includes(owner)
        ? <Alert type="warning" message="伙伴资料已变化，请重新选择。"/>
        : <PartnerFact value={{...row,classification:row.classification??null,role}}/>)}
    <Space>
      <Button disabled={!owner} onClick={()=>setOpen(true)}>选择{title}</Button>
      {!owner && '请先选择货主'}
      {value && <Button type="link" onClick={()=>onChange?.()}>解除选择</Button>}
    </Space>
    <Modal destroyOnClose title={'选择'+title} open={open} onCancel={()=>setOpen(false)} footer={null} width={610}>
      <Input.Search allowClear placeholder={'搜索'+title+'代码或名称'} value={search}
        onChange={e=>{setSearch(e.target.value);setPage(1);}}/>
      {list.error && <Alert type="error" message={list.error} action={<Button onClick={()=>void list.reload()}>重试</Button>}/>}
      <Table<PartnerRow> rowKey="id" size="small" loading={list.loading}
        dataSource={list.loading?[]:list.data?.rows} pagination={{current:page,total:list.data?.total,
          pageSize:10,onChange:setPage,showSizeChanger:false}} columns={[
          {title:'代码',dataIndex:'code'},{title:'名称',dataIndex:'name'},
          {title:'分类',render:(_,r)=>r.classification?.name??'—'},
          {title:'版本',dataIndex:'version'},
          {title:'操作',render:(_,r)=><Button type="link" onClick={()=>{
            onChange?.({id:r.id,version:r.version,owner});setOpen(false);
          }}>选用</Button>},
        ]}/>
    </Modal>
  </Space>;
}

export function partnerRef(values:Record<string, unknown>) {
  const v=values.partner as Selection|undefined;
  if (!v) return undefined;
  if (v.owner!==Number(values.owner_id)) throw new Error('货主已变化，请重新选择或解除伙伴。');
  return {id:v.id,version:v.version};
}
