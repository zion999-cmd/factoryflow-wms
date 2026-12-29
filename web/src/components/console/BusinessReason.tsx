import { Alert, Button, Form, Pagination, Select } from 'antd';
import { useState } from 'react';
import type { DefinitionItemRow, ReasonRequirement } from '../../api/config';
import type { CapabilityDescription } from '../../api/describe';
import { useCapabilityRead } from './useCapabilityRead';

type Choice = Pick<DefinitionItemRow,'group'|'version'|'name'|'code'>;
type Schema = {title?:string; 'x-action'?:string; properties?:{group?:{const?:string}}};

export function classification(description: Pick<CapabilityDescription,'input_schema'> | null, action: unknown) {
  const schema = description?.input_schema;
  for (const branch of schema?.oneOf ?? [schema]) {
    const ref = branch?.properties?.business_reason as Schema | undefined;
    const group = ref?.properties?.group?.const;
    if (group && (!ref?.['x-action'] || ref['x-action'] === action)) {
      return {group, title:ref?.title ?? '业务原因分类'};
    }
  }
}

const limit=15;
const key=(r:Choice)=>r.code+'@'+r.version;
const label=(r:Choice)=>r.name+' · '+r.code+' · 版本 '+r.version;

export function DefinitionPicker({value,onChange,group,title}:{value?: Choice; onChange?:(r?:Choice)=>void;
  group:string;title:string}) {
  const [search,setSearch]=useState('');
  const [page,setPage]=useState(1);
  const {data,loading,error,reload}=useCapabilityRead<{rows:Choice[]; total:number; requirement?:ReasonRequirement}>(
    'CAP-CFG-001',{action:'list_items',group,active:true,search,offset:(page-1)*limit,limit});
  const rows=data?.rows ?? [];
  const total=data?.total ?? 0;
  const policy=data?.requirement;
  const required=policy?.group===group && policy.required;
  if (!required && !value && !error && !search && !total) return null;
  return <>
    {error && <Alert type="error" message={error}
      action={<Button onClick={()=>void reload()}>重新读取</Button>}/>}
    <div style={{display:'flex',alignItems:'center',justifyContent:'space-between',marginBottom:6}}>
      <span>{title}{required && '（必选）'}</span>
      <Button type="link" size="small" onClick={()=>void reload()}>刷新分类</Button>
    </div>
    {required && !policy.available && <Alert type="error" message="暂无有效原因，请联系配置人员启用后刷新。"/>}
    <Select style={{width:'100%'}} showSearch allowClear filterOption={false} labelInValue aria-label={title}
      placeholder={required?'请选择有效的企业分类（必选）':'选择企业分类（可选）'} loading={loading}
      value={value ? {value:key(value),label:label(value)} : undefined}
      options={loading?[]:rows.map(r=>({value:key(r),label:label(r)}))}
      onSearch={term=>{setSearch(term);setPage(1);}}
      onChange={v=>{
        onChange?.(rows.find(r=>key(r)===v?.value));
        setSearch('');setPage(1);
      }}
      dropdownRender={menu=><>{menu}{total>limit&&<div onMouseDown={e=>e.preventDefault()}>
        <Pagination size="small" current={page} pageSize={limit} total={total}
          onChange={setPage} showSizeChanger={false}/>
      </div>}</>}/>
  </>;
}

export function BusinessReason({group,title}:{group:string;title:string}) {
  return <Form.Item name="business_reason" preserve={false} noStyle>
    <DefinitionPicker group={group} title={title}/>
  </Form.Item>;
}
