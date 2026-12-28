import { useState } from 'react';
import { Alert, Button, Card, Input, Space, Table, Tag, Typography } from 'antd';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { useSubmission } from '../../api/submission';

type Level = 'goal'|'current'|'history';
type Choice = {connection:string;model:string;sharing:Level};
type History = Choice & {version:number;enabled:boolean;actor:string;at:string;reason:string};
type Catalog = {
  version:number; history:History[]; note:string;
  stats:{jobs:number;failed:number;responses:number;reported:number;unmetered:number};
  connections:{connection:string;protocol:string;remote:boolean;levels:Level[];models:string[];credential:boolean}[];
};
type Reply = {version:number;state?:string;profile?:Choice;reported?:number;enabled?:boolean};
const levels = {goal:'仅本次目标',current:'本次目标、页面和本任务回执摘要',history:'本次任务与同范围历史摘要'};

export function ModelSettings(){
  const [offset, page]=useState(0);
  const catalog=useCapabilityRead<Catalog>('CAP-AIM-001',{offset});
  const [choice, pick]=useState<Choice>({connection:'',model:'',sharing:'goal'});
  const [reason, explain]=useState('');
  const [proof, setProof]=useState<{ref:string;version:number}>();
  const [notice, show]=useState('');
  const [pending, wait]=useState('');
  const [busy, lock]=useState(false);
  const submit=useSubmission();
  const data=catalog.data;
  const selected=data?.connections.find(row=>row.connection===choice.connection);
  const ready=!!selected?.models.includes(choice.model)&&selected.levels.includes(choice.sharing);
  const blocked=busy||!!pending||catalog.loading;
  function select(next:Choice){
    pick({connection:next.connection,model:next.model,sharing:next.sharing});
    setProof(undefined);show('');
  }
  function done(reply:Reply,ref:string){
    wait('');setProof(undefined);
    if(reply.state){
      if(reply.state==='compatible'&&reply.profile){
        select(reply.profile);setProof({ref,version:reply.version});
        show('连接和工具检测通过，十五分钟内可发布。用量 '+(reply.reported??'未报告'));
      } else show(reply.state==='incompatible'?'连接成功，但工具调用不兼容。':'未获得有效响应，请核对服务、凭据和协议。');
    }else{
      show('已发布第 '+reply.version+' 版，模型已'+(reply.enabled?'启用':'停用')+'。');
      explain('');page(0);void catalog.reload();
    }
  }
  async function run(action:'test'|'enable'|'disable'|'lookup'){
    if(!data||busy)return;
    lock(true);show('');
    try{
      if(action==='lookup'){
        const outcome=await submit.reconcile(pending);
        if(outcome.kind==='executed') done(outcome.result as Reply,pending);
        else show('仍未能核实，请保留原命令并稍后重查。');
        return;
      }
      const test=action==='test';
      const response=await submit.write(test?'CAP-AIM-002':'CAP-AIM-003',
        test?{...choice,version:data.version}:{version:data.version,enabled:action==='enable',reason:reason.trim(),
          ...(action==='enable'?{probe_ref:proof?.ref}:{})});
      const {record}=response;
      if(response.kind==='done')done(record.result as Reply,record.commandRef);
      else if(response.kind==='refused')show(record.message||'操作未获准，请刷新版本。');
      else {wait(record.commandRef);show('结果未核实，请查询原回执。');}
    } finally{lock(false);}
  }
  if(!data)return <Alert type={catalog.error?'error':'info'} message={catalog.error||'读取模型配置中'} action={<Button onClick={()=>void catalog.reload()}>刷新</Button>}/>;
  const {stats,version,connections,history}=data;
  return <Card title={'助手模型 · '+(version?'发布版本 '+version:'部署初始配置')}
    extra={<Button disabled={busy} onClick={()=>{setProof(undefined);void catalog.reload();}}>刷新版本</Button>}>
    <Space direction="vertical" style={{width:'100%'}} size="middle">
      <Typography.Text>近 24 小时启动 {stats.jobs} 个模型任务，失败 {stats.failed} 个。收到 {stats.responses} 次有效响应，已报告 {stats.reported} Token，另有 {stats.unmetered} 次未报告。检测流量另计。</Typography.Text>
      {!connections.length&&<Alert type="warning" message={data.note||'未登记连接，请由部署人员在服务端配置受信地址及允许的模型。'}/>}
      <Space wrap>
        <label>连接 <select disabled={blocked} value={choice.connection} onChange={e=>select({connection:e.target.value,model:'',sharing:'goal'})}>
          <option value="">请选择</option>{connections.map(item=><option value={item.connection} key={item.connection}>{item.connection} · {item.remote?'远程':'本机'}</option>)}
        </select></label>
        <label>模型 <select disabled={blocked||!selected} value={choice.model} onChange={e=>select({...choice,model:e.target.value})}>
          <option value="">请选择</option>{selected?.models.map(m=><option key={m}>{m}</option>)}
        </select></label>
        <label>发送范围 <select disabled={blocked||!selected} value={choice.sharing} onChange={e=>select({...choice,sharing:e.target.value as Level})}>
          {selected?.levels.map(level=><option key={level} value={level}>{levels[level]}</option>)}
        </select></label>
        {selected&&<Tag>{selected.protocol} · {selected.credential?'服务端凭据已绑定':'未使用密钥'}</Tag>}
        <Button disabled={blocked||!ready} onClick={()=>void run('test')}>检测连接与工具</Button>
      </Space>
      <Typography.Text type="secondary">检测只发送固定问题。启停影响所有用户，正在进行的推理无法撤回。恢复历史配置请重新检测并发布。</Typography.Text>
      <Space wrap>
        <Input aria-label="发布依据" value={reason} disabled={blocked} onChange={e=>explain(e.target.value)} maxLength={180} placeholder="填写发布依据，严禁输入密钥"/>
        <Button type="primary" disabled={blocked||!ready||proof?.version!==version||!reason.trim()} onClick={()=>void run('enable')}>发布启用</Button>
        <Button danger disabled={blocked||!reason.trim()} onClick={()=>void run('disable')}>发布停用</Button>
      </Space>
      {notice&&<Alert message={notice} type={pending?'warning':'info'}/>}
      {pending&&<Button disabled={busy} onClick={()=>void run('lookup')}>核实原回执</Button>}
      <Table<History> size="small" dataSource={history} rowKey="version" pagination={false} scroll={{x:720}} columns={[
        {title:'版本',dataIndex:'version'}, {title:'发布人',dataIndex:'actor'},
        {title:'时间',render:(_,r)=>new Date(r.at).toLocaleString()},
        {title:'配置',render:(_,r)=>r.enabled?r.connection+' / '+r.model+' · '+levels[r.sharing]:'停用'},
        {title:'依据',dataIndex:'reason'},
        {title:'恢复',render:(_,r)=>r.enabled&&<Button disabled={blocked||!connections.some(o=>o.connection===r.connection&&o.models.includes(r.model)&&o.levels.includes(r.sharing))}
          onClick={()=>select(r)}>载入待检</Button>},
      ]}/>
      <Space><Button disabled={blocked||!offset} onClick={()=>page(offset-10)}>上一页</Button>
        <Button disabled={blocked||offset+10>=version} onClick={()=>page(offset+10)}>下一页</Button></Space>
    </Space>
  </Card>;
}
