import { useState, useEffect } from 'react';
import { Button, Drawer, Input, Space, Alert, Typography } from 'antd';
import { useCapabilityRead } from '../components/console/useCapabilityRead';

type Article = {title:string;category:string;source:string;body:string};
type Result = {version:number;edition:string;release:string;rows:Article[];total:number;offset:number};

export function Handbook(){
  const [open,show]=useState(false);
  const [text,edit]=useState('');
  const [category,choose]=useState('');
  const [search,set]=useState<{query:string;category?:string;offset:number}|null>(null);
  const {data,error,loading}=useCapabilityRead<Result>('CAP-KB-001',open?search:null);
  // Pagination may disable the focused button on the last page.
  useEffect(()=>{
    if(!open)return;
    const close=(event:KeyboardEvent)=>{if(event.key==='Escape'&&!event.isComposing)show(false);};
    document.addEventListener('keydown',close);
    return ()=>document.removeEventListener('keydown',close);
  },[open]);
  function submit(){
    if(text.trim())set({query:text.trim(),offset:0,...category?{category}:{}});
  }
  return <>
    <Button size="small" onClick={()=>show(true)}>查手册</Button>
    <Drawer title="产品知识" open={open} width={490} onClose={()=>show(false)}>
      <Space direction="vertical" style={{width:'100%'}}>
        <Typography.Text type="secondary">仅检索产品资料。库存、任务与审批结果须另查实时业务回执。</Typography.Text>
        <select aria-label="资料分类" value={category} onChange={e=>{choose(e.target.value);set(null);}}>
          <option value="">全部分类</option>{['产品规则','操作手册','岗位模板','能力契约','通用知识'].map(k=><option key={k}>{k}</option>)}
        </select>
        <Input.Search aria-label="业务关键词" value={text} maxLength={160} onChange={e=>{edit(e.target.value);set(null);}}
          loading={loading} onSearch={submit} enterButton="检索资料" placeholder="例如，如何盲盘复盘"/>
        {error&&search&&<Alert type="error" message={error}/>}
        {data&&search&&!loading&&<>
          <div>{data.edition} · 修订 {data.release} · {data.version?'发布版 '+data.version:'随附版'} · 共 {data.total} 条</div>
          {!data.total&&<p>没有匹配的资料，请更换关键词或核对岗位权限。</p>}
          {data.rows.map((r,i)=><article key={i}>
            <strong>{r.title}</strong> · {r.category}
            <p>{r.body}</p><Typography.Text type="secondary">来源 {r.source}</Typography.Text>
          </article>)}
          <Space><Button disabled={!data.offset} onClick={()=>set({...search,offset:data.offset-5})}>上一页</Button>
            <Button disabled={data.offset+data.rows.length>=data.total} onClick={()=>set({...search,offset:data.offset+5})}>下一页</Button></Space>
        </>}
      </Space>
    </Drawer>
  </>;
}
