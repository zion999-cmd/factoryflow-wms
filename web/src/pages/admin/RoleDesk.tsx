import { useEffect, useState } from 'react';
import { Alert, Button, Checkbox, Drawer, Input, Modal, Select, Space, Table, Tabs, Tag, message } from 'antd';
import { CopyOutlined, HistoryOutlined, PlusOutlined } from '@ant-design/icons';
import { useSession } from '../../app/session-context';
import { roleDirectory, roleImpact, updateRole, createCustomRole,
  type RoleDirectory, type RoleRow, type RoleImpact, type PrincipalDetail } from '../../api/client';
import { describeError } from '../../api/errors';
import { topics } from '../dashboard/riskCatalog';
import './roles.css';

const effects:Record<string,string>={read:'只读查询',write:'变更业务事实',high_risk:'高风险操作'};
function requirement(key:string,label:string) {
  if (key.startsWith('CAP-ALR-')) return topics.find(t=>t.value===label)?.label??label;
  if (key.startsWith('CAP-SCH-')) {
    const [who,topic] = label.split('risk.');
    return topic ? who+' · '+(topics.find(t=>t.value===topic)?.label??topic) :
      label.replace('cycle',' · 循环盘点').replace('replenish',' · 补货');
  }
  return label;
}

type Source = Pick<RoleRow,'name'|'permissions'|'code'>;
type Edit = {role?:RoleImpact; from?:Source};
const policy = {human:'岗位操作',query:'授权查询',proposal:'确认后提案',approval:'独立审批'};
const historyNames:Record<string,string> = {
  'role.created':'创建角色','role.permissions_replaced':'调整权限','role.disabled':'停用','role.enabled':'启用',
};

export function GrantExplanation({detail}:{detail:PrincipalDetail}) {
  const { warehouses, owners } = useSession();
  const e = detail.effective;
  if (!e) return <Alert type="warning" message="此版本未返回有效权限依据，请核对服务版本。"/>;
  const labels = (ids:number[], pool:typeof warehouses) => ids.map(id => pool.find(x=>x.id===id)?.name ?? '范围外对象').join('、') || '未分配';
  const rights = e.permissions;
  return <section className="grants">
    <strong>{e.restriction}</strong>
    {!rights.includes('*.global') && <><p>仓库 · {labels(e.warehouse_ids,warehouses)}</p>
      <p>货主 · {labels(e.owner_ids,owners)}</p></>}
    {e.delegator && <Alert type="info" message={'仅保留与委托人 '+e.delegator+' 共同持有的权限和范围'}/>}
    <p>审批资格 · {rights.includes('admin.authorize')?'独立授权复核':rights.includes('approval.decide')?'业务审批，仍需核实业务范围和职责分离':'无通用审批权'}</p>
    <p>助手 · {rights.includes('copilot.use')?rights.includes('copilot.remote')?'可用，远程发送仍需确认':'仅限本地使用':'未授权'}</p>
    <strong>有效权限共 {rights.length} 项</strong>
    <Table size="small" rowKey="permission" dataSource={Object.entries(e.origins).map(([permission,roles])=>({permission,roles}))}
      pagination={{pageSize:8,hideOnSinglePage:true}} columns={[
        {title:'权限',render:(_,r)=><>{r.permission}{!rights.includes(r.permission)&&<Tag>未生效</Tag>}</>},
        {title:'来自启用角色',render:(_,r)=>r.roles.map(role=><Tag key={role}>{role}</Tag>)},
      ]}/>
  </section>;
}

function Assignments({role}:{role:RoleImpact}) {
  return <div>持有人显式分配范围 · {role.assigned.warehouses} 个仓库、{role.assigned.owners} 个货主。全局岗位及委托需另核对个人有效权限。</div>;
}

export function RoleDesk({roles,loading,reload,toggle}:{roles:RoleRow[];loading:boolean;reload:()=>Promise<void>;toggle:(row:RoleRow)=>Promise<void>}) {
  const {token,session}=useSession();
  const [data,setData]=useState<RoleDirectory>();
  const [error,setError]=useState('');
  const [editing,setEditing]=useState<Edit>();
  const [details,setDetails]=useState<RoleImpact>();
  const [compare,setCompare]=useState<string>();
  const [filter,setFilter]=useState('');
  const [tab,setTab]=useState('local');
  useEffect(()=>{
    let live=true;
    roleDirectory(token).then(x=>{if(live)setData(x);}).catch(e=>{if(live)setError(describeError(e));});
    return ()=>{live=false;};
  },[token]);
  const inspect=async(row:RoleRow, edit:boolean)=>{
    try{
      const impact=await roleImpact(token,row.code);
      if(edit) setEditing({role:impact});
      else {setCompare(undefined);setDetails(impact);}
    }catch(e){message.error(describeError(e));}
  };
  const matches=(r:Source)=>[r.code,r.name,...r.permissions].join(' ').toLowerCase().includes(filter.trim().toLowerCase());
  const sources=[...roles.map(r=>({value:'r:'+r.code,label:'角色 · '+r.name+' · '+r.code,r})),
    ...(data?.templates??[]).map(r=>({value:'t:'+r.code,label:'标准 · '+r.name+' · '+r.code,r}))];
  const other=sources.find(s=>s.value===compare)?.r;
  const names=(list:string[])=>list.map(p=>data?.permissions.find(x=>x.code===p)?.name??p).join('、')||'无';
  const duplicate=(r:Source)=><Button type="link" size="small" icon={<CopyOutlined/>}
    disabled={!data||r.permissions.includes('admin.authorize')} onClick={()=>setEditing({from:r})}>复制新建</Button>;
  return <div className="roleDesk">
    {error&&<Alert type="error" message={error}/>}
    <div className="roleToolbar">
      <Tabs activeKey={tab} onChange={key=>{setTab(key);setFilter('');}} items={[
        {key:'local',label:'实际角色 · '+roles.length},{key:'templates',label:'标准模板 · '+(data?.templates.length??'—')},
      ]}/>
      <Space wrap><Input allowClear placeholder="搜索名称、角色或权限" value={filter} onChange={e=>setFilter(e.target.value)}/>
        <Button disabled={!data} type="primary" icon={<PlusOutlined/>} onClick={()=>setEditing({})}>新建角色</Button></Space>
    </div>
    {tab==='templates'?<>
      <p>模板是岗位建议。复制后独立维护，升级模板不改变已授权角色。独立授权复核岗只能用标准岗位。</p>
      <Table size="small" rowKey="code" dataSource={data?.templates.filter(matches)} pagination={{pageSize:12}} columns={[
        {title:'岗位模板',render:(_,r)=><strong>{r.name}</strong>},
        {title:'岗位职责',dataIndex:'description'},
        {title:'权限',width:'38%',render:(_,r)=>names(r.permissions)},
        {title:'操作',render:(_,r)=>duplicate(r)},
      ]}/>
    </>:<Table size="small" rowKey="code" loading={loading} dataSource={roles.filter(matches)} scroll={{x:930}}
        pagination={{pageSize:15,showSizeChanger:false,hideOnSinglePage:true}} columns={[
      {title:'角色',width:215,render:(_,r)=><><strong>{r.name}</strong><small>{r.code} · 版本 {r.version}</small></>},
      {title:'成员',dataIndex:'principal_count',width:70},
      {title:'状态',width:84,render:(_,r)=><Tag color={r.active?'green':undefined}>{r.active?'启用':'停用'}</Tag>},
      {title:'主要权限',render:(_,r)=><span>{names(r.permissions.slice(0,3))}{r.permissions.length>3?' 等 '+r.permissions.length+' 项':''}</span>},
      {title:'操作',width:366,fixed:'right',render:(_,r)=><Space size={2}>
        <Button type="link" size="small" icon={<HistoryOutlined/>} onClick={()=>void inspect(r,false)}>使用与历史</Button>
        {duplicate(r)}
        <Button type="link" size="small" disabled={!data||r.permissions.includes('admin.authorize')} onClick={()=>void inspect(r,true)}>维护权限</Button>
        <Button type="link" size="small" disabled={r.permissions.includes('admin.authorize')} danger={r.active}
          onClick={()=>void toggle(r)}>{r.active?'停用':'启用'}</Button>
      </Space>},
    ]}/>}
    {details&&<Drawer open title={details.name+' · 版本 '+details.version} width={600} onClose={()=>setDetails(undefined)}>
      <p>持有人 {details.principal_count} 人，启用账号 {details.active_principal_count} 人</p>
      <Assignments role={details}/>
      {details.principals.map(p=><Tag key={p.code}>{p.code}{p.status==='active'?'':' · 停用'}</Tag>)}
      <h3>当前权限</h3><p>{names(details.permissions)}</p>
      <Select style={{width:'100%'}} allowClear showSearch optionFilterProp="label" placeholder="选择实际角色或标准模板比较" options={sources}
        value={compare} onChange={setCompare}/>
      {other&&<><p>仅当前角色 · {names(details.permissions.filter(p=>!other.permissions.includes(p)))}</p>
        <p>仅对比对象 · {names(other.permissions.filter(p=>!details.permissions.includes(p)))}</p></>}
      <h3>变更记录</h3>
      {!details.history.length&&<p>未记录早期版本，不推断授权历史。</p>}
      {details.history.map((h,i)=><article key={i}><strong>{historyNames[h.action]} · {h.version?'版本 '+h.version:'版本未知'}</strong>
        <small>{h.actor} · {new Date(h.at).toLocaleString()}</small>
        <p>{h.name} · {h.permissions?names(h.permissions):'未记录当时权限'}</p></article>)}
    </Drawer>}
    {editing&&data&&token&&<RoleEditor data={data} edit={editing} token={token} actor={session?.principal_id}
      close={()=>setEditing(undefined)} saved={code=>{setEditing(undefined);setTab('local');setFilter(code);void reload();}}/>}
  </div>;
}

function RoleEditor({data,edit,token,actor,close,saved}:{data:RoleDirectory;edit:Edit;token:string;actor?:string;close:()=>void;saved:(code:string)=>void}) {
  const {role,from}=edit;
  const [name,setName]=useState(role?.name??(from?from.name+' 副本':''));
  const [code,setCode]=useState(role?.code??'');
  const [picked,setPicked]=useState<string[]>(role?.permissions??from?.permissions??[]);
  const [area,setArea]=useState('');
  const [q,setQ]=useState('');
  const [selected,setSelected]=useState(false);
  const [focus,setFocus]=useState('');
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const own=role?.principals.some(x=>x.code===actor);
  const match=(p:string)=>data.actions.filter(a=>a.required.includes(p)||Object.values(a.extra).some(rights=>rights.includes(p)));
  const visible=data.permissions.filter(p=>(!area||p.area===area)&&(!selected||picked.includes(p.code))&&
    (!q||[p.name,p.area,p.description,p.code,...match(p.code).map(a=>a.name+' '+a.key+' '+(a.action??''))].join(' ').toLowerCase().includes(q.toLowerCase())));
  const inspect=data.permissions.find(p=>p.code===focus);
  const union=(add:string[],remove:string[])=>setPicked([...new Set([...picked.filter(p=>!remove.includes(p)),...add])]);
  const old=role?.permissions??[];
  const describe=(list:string[])=>list.map(p=>data.permissions.find(x=>x.code===p)?.name??p).join('、')||'无';
  const changed=picked.filter(p=>!old.includes(p));
  const removed=old.filter(p=>!picked.includes(p));
  const submit=async()=>{
    if(busy)return;
    setBusy(true);setError('');
    try{
      if(role)await updateRole(token,role.code,picked,role.version,name.trim());
      else await createCustomRole(token,code.trim(),name.trim(),picked);
      message.success(role?'角色权限已更新':'角色已创建');
      saved(code.trim());
    }catch(e){setError(describeError(e));}finally{setBusy(false);}
  };
  const group=visible.filter(p=>p.code!=='admin.authorize').map(p=>p.code);
  const all=group.length>0&&group.every(p=>picked.includes(p));
  return <Modal open width={970} title={role?'角色权限 · '+role.code:from?'复制角色 · '+from.name:'新建角色'}
    onCancel={close} maskClosable={false} closable={!busy} keyboard={!busy} cancelButtonProps={{disabled:busy}}
    okText={role?'保存权限':'创建角色'} onOk={()=>void submit()} confirmLoading={busy}
    okButtonProps={{disabled:own||!name.trim()||!code.trim()||picked.includes('admin.authorize')}}>
    <div className="roleEditor">
      <Space wrap>
        <Input aria-label="角色名称" maxLength={120} placeholder="角色名称" value={name} onChange={e=>setName(e.target.value)}/>
        {!role&&<Input aria-label="角色编码" maxLength={64} placeholder="唯一角色编码" value={code} onChange={e=>setCode(e.target.value)}/>}
        <span>{role?'版本 '+role.version+' · 影响 '+role.principal_count+' 人':'新角色尚未分配人员'}</span>
      </Space>
      {role&&<Assignments role={role}/>}
      {role&&<div>持有人 · {role.principals.map(p=>p.code).join('、')||'无'}</div>}
      <Space wrap>
        <Select aria-label="权限领域" style={{width:140}} value={area} onChange={setArea}
          options={['',...new Set(data.permissions.map(p=>p.area))].map(x=>({label:x||'全部领域',value:x}))}/>
        <Input allowClear placeholder="搜索权限、编码或业务动作" value={q} onChange={e=>setQ(e.target.value)}/>
        <Checkbox checked={selected} onChange={e=>setSelected(e.target.checked)}>只看已选 {picked.length}</Checkbox>
        <Button disabled={!area||!group.length} onClick={()=>all?union([],group):union(group,[])}>{all?'清除本组':'全选本组'}</Button>
      </Space>
      <div className="grantColumns">
        <div>
          {visible.map(p=><div key={p.code} className={focus===p.code?'grantItem current':'grantItem'}>
            <Checkbox disabled={p.code==='admin.authorize'} checked={picked.includes(p.code)}
              onChange={e=>e.target.checked?union([p.code],[]):union([],[p.code])}>{p.name}</Checkbox>
            <Button type="link" size="small" onClick={()=>setFocus(p.code)}>{p.code}</Button>
          </div>)}
          {!visible.length&&<p>无匹配权限，请更换领域或清空筛选。</p>}
        </div>
        <div>
          {inspect?<>
            <strong>{inspect.area} · {inspect.name}</strong>
            <p>{inspect.description} · {inspect.review?'敏感授权需独立复核':'读取仍受授权范围限制'}</p>
            {focus==='admin.authorize'&&<Alert type="warning" message="授权复核人不能兼任其他岗位，请分配独立标准角色。"/>}
            {match(focus).map((a,i)=><article key={i}>
              <strong>{a.name} {a.action==='live'?'实时查询':a.action}</strong><small>{a.key} · {a.actor} · {a.scope} · {policy[a.ai]}</small>
              <small>关联入口 · {a.entries.join(' / ')} · {effects[a.effect]??a.effect}</small>
              <div>{a.approval.length?'须独立审批 · ':''}本角色尚缺 · {describe(a.required.filter(p=>!picked.includes(p)))}</div>
              {Object.entries(a.extra).map(([k,v])=><div key={k}>{requirement(a.key,k)} 另需 · {describe(v)}</div>)}
            </article>)}
          </>:<><strong>本次变更</strong><p>新增 · {describe(changed)}</p><p>移除 · {describe(removed)}</p>
            <p>点击权限编码核对关联动作、范围与依赖。可组合多个角色，服务端会重新检查人员、职责及业务条件。</p></>}
          {inspect&&<Button type="link" onClick={()=>setFocus('')}>返回变更摘要</Button>}
        </div>
      </div>
      {picked.includes('*.global')&&<Alert type="warning" message="此角色含全局范围，可能扩大其他岗位可见的数据。"/>}
      {own&&<Alert type="warning" message="不能修改自己持有的角色，请由其他管理员办理。"/>}
      {error&&<Alert showIcon type="error" message={error}/>}
    </div>
  </Modal>;
}
