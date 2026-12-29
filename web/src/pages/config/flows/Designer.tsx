import { Alert, Button, Card, Input, Modal, Select, Space, Spin, Table, Tag, message } from 'antd';
import { useEffect, useState } from 'react';
import { useSession } from '../../../app/session-context';
import { describeError } from '../../../api/errors';
import { useSubmission } from '../../../api/submission';
import { Page } from '../../../components/Page';
import { Board } from './Board';
import { Inspector, Value } from './Fields';
import { labels, read, topics, type Data, type Fact, type Graph, type Preview, type Topic } from './model';

export function Designer() {
  const {can,session}=useSession();
  const [topic,choose]=useState<Topic>('opening');
  const [dirty,mark]=useState(false);
  function replace(action:()=>void) {
    const go=()=>{mark(false);action();};
    if(!dirty)go();
    else Modal.confirm({title:'放弃本页未保存的修改？',onOk:go});
  }
  return <Page title="企业流程" breadcrumb={['基础配置','企业流程']}
    description="选择业务主题，设置岗位与分支。新版本仅影响新业务，在办流程继续使用原版。">
    {can('config.manage')&&session?.global_scope?
      <Workspace key={topic} topic={topic} choose={t=>replace(()=>choose(t))} dirty={dirty} mark={mark} replace={replace}/>:
      <Alert message="请联系拥有全局配置权限的实施人员。" type="warning"/>}
  </Page>;
}

function Workspace({topic,choose,dirty,mark,replace}:{topic:Topic;choose:(t:Topic)=>void;dirty:boolean;
  mark:(v:boolean)=>void;replace:(a:()=>void)=>void}) {
  const {token}=useSession();
  const {write}=useSubmission();
  const [data,set]=useState<Data>();
  const [graph,draw]=useState<Graph>();
  const [id,select]=useState('');
  const [busy,working]=useState(false);
  const [error,fail]=useState('');
  const [reason,explain]=useState('');
  const [preview,show]=useState<(Preview & {retire:boolean})>();
  const [path,highlight]=useState<string[]>([]);
  const [facts,fill]=useState<Record<string,Fact>>({});
  const [offset,page]=useState(0);
  const [history,list]=useState<Data>();
  const [tick,refresh]=useState(0);
  function reset(){show(undefined);highlight([]);fail('');}
  function update(g:Graph){reset();draw(g);mark(true);}
  useEffect(()=>{
    const a=new AbortController();
    read<Data>(token,topic,'flow_read',{},a.signal).then(r=>{
      if(a.signal.aborted)return;
      const g=r.current?.graph??r.template;
      draw(g);set(r);select(g.nodes[0]?.id??'');list(r);page(0);
    }).catch(e=>{if(!a.signal.aborted)fail(describeError(e));});
    return ()=>a.abort();
  },[token,topic,tick]);
  function reload(){reset();mark(false);set(undefined);draw(undefined);explain('');refresh(t=>t+1);}
  async function act(work:()=>Promise<void>){
    if(busy)return;
    working(true);fail('');
    try{await work();}catch(e){fail(describeError(e));show(undefined);}finally{working(false);}
  }
  const n=graph?.nodes.find(t=>t.id===id)??graph?.nodes[0];
  const version=data?.version;
  const base={version,reason:reason.trim()};
  const prepare=(retire:boolean)=>act(async()=>{
    const result=await read<Preview>(token,topic,'flow_preview',{...base,retire});
    show({...result,retire});
  });
  const save=(action:string)=>act(async()=>{
    const outcome=await write('CAP-DOC-006',{topic,action,...base,...(action==='flow_save'?{graph}:{digest:preview?.digest})});
    show(undefined);
    if(outcome.kind==='done'){
      message.success(action==='flow_save'?'已保存草稿':action==='flow_publish'?'已发布企业流程':'已停用企业流程');
      reload();
    }else if(outcome.kind==='refused')fail(describeError(outcome.error));
    else fail('提交结果待核实，请先检查提交记录和版本。');
  });
  const simulate=()=>act(async()=>{
    highlight([]);
    const result=await read<{path:string[]}>(token,topic,'flow_simulate',{version,graph,facts});
    highlight(result.path);
  });
  const versions=(start:number,revision?:number)=>act(async()=>{
    const r=await read<Data>(token,topic,'flow_read',{offset:start,revision});
    if(version!==r.version)throw Error('配置版本已变化，请重新读取。');
    page(start);list(r);
    if(revision&&r.current){update(r.current.graph);select(r.current.graph.nodes[0]?.id??'');}
  });
  const inputs=new Set<string>(topic==='receipt'?['quality']:[]);
  graph?.nodes.forEach(t=>{if(t.condition){
    const f=t.condition.field;
    if(f!=='inspection')inputs.add(f);
    if(f==='qty')inputs.add('unit');
  }});
  const changes=preview?.changes;
  return <Spin spinning={busy||(!data&&!error)}>
    <Space direction="vertical" size="middle" style={{width:'100%'}}>
      <Space wrap>
        <Select aria-label="业务主题" style={{width:190}} value={topic} onChange={choose}
          options={Object.entries(topics).map(([value,label])=>({value,label}))}/>
        <Tag color={data?.active?'green':'default'}>{data?.active?'生效版 '+data.active.version:'按原业务规则办理'}</Tag>
        {data?.current&&<Tag>最近版本 {version} · {labels[data.current.state]}</Tag>}
        {dirty&&<Tag color="orange">有未保存修改</Tag>}
        <Button onClick={()=>replace(reload)}>重新读取</Button>
        {data&&<Button onClick={()=>replace(()=>{update(data.template);select('start');})}>使用标准模板</Button>}
      </Space>
      {error&&<Alert showIcon type="error" message={error}/>}
      {data&&graph&&n&&<>
        <div className="ff-flow-layout">
          <Board topic={topic} graph={graph} selected={n} select={select} path={path} update={update}/>
          <Inspector key={n.id} topic={topic} data={data} graph={graph} n={n} update={update}
            edit={patch=>update({...graph,nodes:graph.nodes.map(t=>t.id===n.id?{...t,...patch}:t)})}
            remove={()=>{
              update({nodes:graph.nodes.filter(t=>t.id!==n.id),edges:graph.edges.filter(e=>e.from!==n.id&&e.to!==n.id)});
              select('start');
            }}/>
        </div>
        <Card size="small" title="检查与模拟" extra="仅试算路径">
          <Space wrap align="end">
            {[...inputs].map(field=><div style={{width:175}} key={field}>{labels[field]}
              <Value data={data} topic={topic} field={field} value={facts[field]}
                change={v=>{highlight([]);fill({...facts,[field]:v});}}/>
            </div>)}
            <Button onClick={simulate}>检查并模拟</Button>
          </Space>
          {path.length>0&&<Alert type="success" showIcon message={path.map(k=>graph.nodes.find(t=>t.id===k)?.title).join(' → ')}/>}
        </Card>
        <Space wrap>
          <Input maxLength={255} style={{width:340}} value={reason} placeholder="填写保存或发布原因" onChange={e=>{explain(e.target.value);show(undefined);}}/>
          <Button disabled={!base.reason} onClick={()=>void save('flow_save')}>保存草稿</Button>
          <Button type="primary" disabled={dirty||!base.reason||data.current?.state!=='draft'} onClick={()=>prepare(false)}>比较并预览发布</Button>
          <Button danger disabled={dirty||!data.active||!base.reason} onClick={()=>prepare(true)}>预览停用</Button>
        </Space>
        <Table rowKey="version" size="small" dataSource={history?.rows} pagination={false}
          columns={[{title:'版本',dataIndex:'version'},{title:'状态',render:(_,r)=>labels[r.state]},
            {title:'变更人',dataIndex:'actor'},{title:'记录时间',render:(_,r)=>new Date(r.at).toLocaleString()},
            {title:'原因',dataIndex:'reason'},{title:'操作',render:(_,r)=><Button type="link" onClick={()=>replace(()=>void versions(offset,r.version))}>复制到画布</Button>}]}/>
        <Space><Button disabled={!offset} onClick={()=>versions(offset-10)}>上页</Button>
          <Button disabled={!history?.more} onClick={()=>versions(offset+10)}>下页</Button></Space>
      </>}
    </Space>
    <Modal title={preview?.retire?'停用企业流程':'核实发布影响'} open={!!preview} onCancel={()=>show(undefined)}
      confirmLoading={busy} okText={preview?.retire?'确认停用':'确认发布'} onOk={()=>void save(preview?.retire?'flow_retire':'flow_publish')}>
      {changes&&preview&&<>
        <p>{topics[topic]} · 当前生效 {data?.active?.version??'无'} · 原版本在办 {preview.in_flight} 笔</p>
        <p>新增节点 · {changes.added.join('、')||'无'}</p><p>移除节点 · {changes.removed.join('、')||'无'}</p>
        <p>变更节点 · {changes.changed.join('、')||'无'} · 连线{changes.rewired?'已变化':'不变'}</p>
        <p>{base.reason}</p>
        <Alert type="info" message={preview.retire?'新申请将恢复原业务审批及作业规则。':'在办流程保留既有岗位及条件。'}/>
      </>}
    </Modal>
  </Spin>;
}
