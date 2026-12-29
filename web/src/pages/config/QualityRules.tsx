import { Alert, Button, Card, Checkbox, Input, List, Space, Table, Tag } from 'antd';
import { useState } from 'react';
import { Page } from '../../components/Page';
import { useSession } from '../../app/session-context';
import { useSubmission } from '../../api/submission';
import { describeError } from '../../api/errors';

const names = {AVAILABLE:'可用', QUARANTINE:'待检', BLOCKED:'质量冻结'};
type Status = keyof typeof names;
type Rules = Record<Status, Status[]>;
type Difference = {source:Status;target:Status;enabled:boolean;approval:boolean};
type Revision = {version:number;reason:string|null;at:string;differences:Difference[]};
type Details = {allowed:Rules; transitions:Rules; version:number|null;approval_required:[Status,Status][];
  rows:Revision[]; more:boolean;impact?:{differences:Difference[];digest:string}};
function changes(rows:Difference[]) {
  return rows.map(r=><div key={r.source+r.target}>
    <Tag color={r.enabled?'green':'orange'}>{r.enabled?'开放':'停用'}</Tag>
    {names[r.source]} → {names[r.target]}{r.approval && ' · 须独立审批'}
  </div>);
}

export function QualityRules() {
  const {scope,scopeGeneration}=useSession();
  return <Page title="质量转换规则" breadcrumb={['基础配置','质量转换规则']}
    description="按仓库限制可用、待检和质量冻结之间的转换。所有货主共用本仓规则。">
    {scope.warehouseId?<Editor key={scopeGeneration} warehouse={scope.warehouseId}/>:
      <Alert type="info" showIcon message="请先在顶部选择仓库。"/>}
  </Page>;
}

function Editor({warehouse}:{warehouse:number}) {
  const {scope}=useSession();
  const {write}=useSubmission();
  const [current,setCurrent]=useState<Details>();
  const [target,setTarget]=useState<Rules>();
  const [impact,setImpact]=useState<Details['impact']>();
  const [reason,setReason]=useState('');
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [published,setPublished]=useState(0);
  const [page,setPage]=useState(1);
  const [history,setHistory]=useState<Details>();
  const request=async(action:'get_rules'|'preview_rule'|'set_rule',offsetPage=1,historyOnly=false)=>{
    setBusy(true);setError('');setPublished(0);
    try {
      const command=action==='get_rules'?{offset:(offsetPage-1)*10,limit:10}
        :{transitions:target,expected_version:current?.version??0,change_reason:reason,
          ...(action==='set_rule'?{impact_digest:impact?.digest}:{})};
      const outcome=await write('CAP-IE-003',{action,warehouse_id:warehouse,...command});
      if(outcome.kind!=='done') {
        setImpact(undefined);
        if(outcome.kind==='refused') setError(describeError(outcome.error));
        if(outcome.kind==='unknown') setError('结果待核实，请在提交记录确认后重新读取。');
        if(outcome.kind==='duplicate') setError('正在处理，请先核对上一笔提交。');
        return;
      }
      const result=outcome.record.result as Details;
      if(action==='preview_rule'){setImpact(result.impact);return;}
      if(historyOnly && result.version!==current?.version) {
        setImpact(undefined);setError('规则版本已变化，请重新读取。');return;
      }
      if(!historyOnly) {
        setCurrent(result);setTarget(result.transitions);setImpact(undefined);setReason('');
      }
      setPage(offsetPage);
      if(action==='set_rule') {
        setPublished(result.version??0);setHistory(undefined);
      } else setHistory(result);
    } finally {setBusy(false);}
  };
  const rules=Object.keys(names) as Status[];
  const rows=rules.flatMap(source=>(current?.allowed[source]??[]).map(t=>({
    source,target:t,enabled:current?.transitions[source].includes(t),
    approval:current?.approval_required.some(([a,b])=>source===a&&t===b)??false})));
  return <Space direction="vertical" size="middle" style={{width:'100%'}}>
    <Space wrap>
      <Button type={current?'default':'primary'} disabled={busy} onClick={()=>void request('get_rules')}>
        {current?'重新读取并放弃编辑':'读取本仓规则'}</Button>
      {current && <Tag>{current.version?'当前第 '+current.version+' 版':'内置规则'}</Tag>}
    </Space>
    {error&&<Alert type="error" message={error} showIcon/>}
    {!!published&&<Alert type="success" message={'已发布第 '+published+' 版。重新读取可查变更记录。'}/>}
    {current&&target&&<Card title="允许的转换方向" size="small">
      <Table size="small" dataSource={rows} pagination={false} rowKey={r=>r.source+r.target} columns={[
        {title:'转换前',render:(_,r)=>names[r.source]},
        {title:'转换后',render:(_,r)=>names[r.target]},
        {title:'审批要求',render:(_,r)=>r.approval?<Tag color="gold">独立审批</Tag>:'按岗位权限'},
        {title:'当前',render:(_,r)=>r.enabled?'允许':'禁止'},
        {title:'发布后允许',render:(_,r)=><Checkbox aria-label={names[r.source]+'转'+names[r.target]}
          disabled={busy} checked={target[r.source].includes(r.target)} onChange={e=>{
            setTarget({...target,[r.source]:e.target.checked?[...target[r.source],r.target]
              :target[r.source].filter(t=>t!==r.target)});
            setImpact(undefined);setPublished(0);
          }}/>},
      ]}/>
      <p>不能添加新的转换方向或取消强制审批。检验、退货及在库处置执行时核对生效规则，已完成的转换保留原依据。</p>
      <Input.TextArea rows={2} maxLength={255} placeholder="变更理由" disabled={busy} value={reason}
        onChange={e=>{setReason(e.target.value);setImpact(undefined);setPublished(0);}}/>
      <Button style={{marginTop:12}} disabled={busy||!reason.trim()} onClick={()=>void request('preview_rule')}>预览变更</Button>
    </Card>}
    {impact&&target&&<Card title="请核对全仓影响" size="small">
      {changes(impact.differences)}
      {rules.filter(s=>!target[s].length).map(s=><Alert type="warning" key={s} message={names[s]+'将无法转换到其他质量状态。'}/>)}
      <p>请先与检验和退货岗位核实未完成的处置。已停用的方向不能继续执行，恢复时须重新发布。</p>
      <Button type="primary" disabled={busy} onClick={()=>void request('set_rule')}>确认发布本仓规则</Button>
    </Card>}
    {history&&<Card title="变更记录" size="small">
      <List dataSource={history.rows} locale={{emptyText:'尚无可核实的发布记录'}} renderItem={r=>
        <List.Item><div>第 {r.version} 版 · {new Date(r.at).toLocaleString()} · {r.reason||'未记录原因'}
          {changes(r.differences)}</div></List.Item>}/>
      <Space>
        <Button disabled={busy||page===1} onClick={()=>void request('get_rules',page-1,true)}>上一页</Button>
        <Button disabled={busy||!history.more} onClick={()=>void request('get_rules',page+1,true)}>下一页</Button>
      </Space>
    </Card>}
    {current && (scope.ownerId?
      <Applications warehouse={warehouse} owner={scope.ownerId} blocked={busy}/>:
      <Alert message="请选择货主查看实际质量转换与当时的规则版本。" type="info"/>)}
  </Space>;
}

type ApplicationRow = {id:number;at:string;sku:string;location:string;from:Status;to:Status;
  qty:string;uom:string;policy_version:number|null};
function Applications({warehouse,owner,blocked}:{warehouse:number;owner:number;blocked:boolean}) {
  const {write}=useSubmission();
  const [data,setData]=useState<{rows:ApplicationRow[];more:boolean}>();
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [page,setPage]=useState(1);
  async function load(next:number) {
    setBusy(true);setError('');setData(undefined);
    try {
      const result=await write('CAP-IE-003',{action:'history',warehouse_id:warehouse,owner_id:owner,
        limit:10,offset:(next-1)*10});
      if(result.kind==='done'){
        setData(result.record.result as {rows:ApplicationRow[];more:boolean});setPage(next);
      } else setError(result.kind==='refused'?describeError(result.error):'查询结果待核实，请查看提交记录。');
    } finally {setBusy(false);}
  }
  return <Card size="small" title="当前货主的质量转换" extra={
    <Button disabled={blocked||busy} onClick={()=>void load(1)}>查询实际转换</Button>}>
    {error&&<Alert type="error" message={error} showIcon/>}
    {data&&<>
      <Table rowKey="id" size="small" dataSource={data.rows} pagination={false} scroll={{x:720}} columns={[
        {title:'时间',render:(_,r)=>new Date(r.at).toLocaleString()},
        {title:'物料',dataIndex:'sku'},{title:'库位',dataIndex:'location'},
        {title:'数量',render:(_,r)=>r.qty+' '+r.uom},
        {title:'实际转换',render:(_,r)=>names[r.from]+' → '+names[r.to]},
        {title:'采用规则',render:(_,r)=>r.policy_version==null?'版本未知':
          r.policy_version===0?'内置规则':'第 '+r.policy_version+' 版'},
      ]}/>
      <Space>
        <Button disabled={blocked||busy||page===1} onClick={()=>void load(page-1)}>上一页转换</Button>
        <Button disabled={blocked||busy||!data.more} onClick={()=>void load(page+1)}>下一页转换</Button>
      </Space>
    </>}
  </Card>;
}
