import { useState } from 'react';
import { Alert, Button, Card, Checkbox, Input, Space } from 'antd';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { useSubmission } from '../../api/submission';

type Preview={
  digest:string;version:number;
  package:{edition:string;release:string;articles:Array<{source:string;title:string;body:string;category:string;keywords:string}>};
  history:Array<{version:number;release:string;reason:string;at:string;actor:string;digest:string}>;
};

export function Knowledge(){
  const [offset,page]=useState(0);
  const [verified,check]=useState('');
  const [reason,explain]=useState('');
  const [notice,show]=useState('');
  const [pending,wait]=useState('');
  const [busy,lock]=useState(false);
  const {data,loading,error,reload}=useCapabilityRead<Preview>('CAP-KB-002',{offset});
  const submit=useSubmission();
  const fingerprint=data?.version+'-'+data?.digest;
  async function commit(){
    if(!data||busy)return;
    lock(true);
    try{
      let result;
      if(pending){
        const response=await submit.reconcile(pending);
        if(response.kind!=='executed'){show('尚未核实，勿重复发布。');return;}
        result=response.result;
      }else{
        const response=await submit.write('CAP-KB-003',{reason:reason.trim(),version:data.version,digest:data.digest});
        if(response.kind==='refused'){show(response.record.message||'未获准发布，请核实版本。');return;}
        if(response.kind!=='done'){wait(response.record.commandRef);show('尚未核实，勿重复发布。');return;}
        result=response.record.result;
      }
      show('知识包已发布为第 '+(result as {version:number}).version+' 版。');
      wait('');check('');explain('');page(0);void reload();
    }finally{lock(false);}
  }
  return <Card title="知识包核实与发布" extra={<Button disabled={busy} onClick={()=>{check('');void reload();}}>刷新知识包</Button>}>
    {error&&<Alert type="error" message={error}/>}
    {notice&&<Alert message={notice} type={pending?'warning':'info'}/>}
    {data&&<Space direction="vertical" style={{width:'100%'}}>
      <p>当前发布版本 {data.version} · 待审 {data.package.edition} · 修订 {data.package.release} · 共 {data.package.articles.length} 篇</p>
      <details><summary>技术详情</summary>{data.digest}</details>
      <section style={{maxHeight:'40vh',overflow:'auto'}}>
        {data.package.articles.map(a=><article key={a.title}>
          <strong>{a.title}</strong> · {a.category} · 来源 {a.source}
          <p>{a.body}</p><small>关键词 {a.keywords}</small>
        </article>)}
      </section>
      <Checkbox checked={verified===fingerprint} onChange={e=>check(e.target.checked?fingerprint:'')}>已逐项核实现行来源和产品版本，确认内容可公开且不含业务数据</Checkbox>
      <Input aria-label="知识核实依据" value={reason} maxLength={180} onChange={e=>explain(e.target.value)} placeholder="核实依据"/>
      <Button type="primary" disabled={loading||busy||(!pending&&(verified!==fingerprint||!reason.trim()))} onClick={()=>void commit()}>{pending?'核实原回执':'发布知识包'}</Button>
      <h3>发布历史</h3>
      {data.history.map(h=><details key={h.version}><summary>版本 {h.version} · 修订 {h.release} · {h.actor} · {new Date(h.at).toLocaleString()}</summary>{h.reason} · {h.digest}</details>)}
      <Space><Button disabled={loading||!offset} onClick={()=>page(offset-10)}>上一页</Button>
        <Button disabled={loading||offset+10>=data.version} onClick={()=>page(offset+10)}>下一页</Button></Space>
    </Space>}
  </Card>;
}
