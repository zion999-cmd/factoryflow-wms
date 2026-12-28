import { Alert, Button, Card, Checkbox, Input, Pagination, Space, Table, Tag, message } from 'antd';
import { useEffect, useState } from 'react';
import { listApprovals, requestApproval } from '../../api/client';
import { invokeRead } from '../../api/commands';
import { describeError } from '../../api/errors';
import type { ApprovalSummary } from '../../api/types';
import { useSession } from '../../app/session-context';
import { OperationForm } from '../../components/console/OperationForm';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { formats, parseFile, quality, template, type FileKind, type Row } from './openingFile';

const key = 'CAP-OPEN-002';
const fields: Row = { source:'旧系统', snapshot:'截止快照号', cutoff:'截止时间（含时区）', stop_proof:'停写及增量核对凭证',
  restore_proof:'恢复演练凭证', handover:'交接清单号' };
const titles = { rows:'库存明细',controls:'旧账控制数' };
type Scope = { warehouse_id: number; owner_id: number; warehouse:string; owner:string };
type Source = Scope & { rows:Row[]; controls:Row[]; digest:string } & Record<string,unknown>;
type Receipt = Source & { approved_by:string; operator:string; posted_at:string; observed:string;
  ledger:{line:string;qty:string;uom:string}[] };

export function OpeningFacts({facts}:{facts:unknown}) {
  const source = facts as Source;
  return <Space direction="vertical" style={{width:'100%'}}>
    <strong>{source.warehouse} · {source.owner} · {source.rows.length} 行</strong>
    {Object.entries(fields).map(([k,v]) => <div key={k}>{v} · {String(source[k])}</div>)}
    <div>申报其他未结责任为零。请对照原始交接单核查每行物料、质量和占用归属。</div>
    {(['controls','rows'] as const).map(kind => <Table<Row> key={kind} size="small"
      title={() => titles[kind]} dataSource={source[kind]} rowKey={kind === 'rows'?'line':'sku'}
      scroll={{x:'max-content'}} pagination={{pageSize:8,showSizeChanger:false,hideOnSinglePage:true}}
      columns={Object.entries(formats[kind]).map(([k,title])=>({title,dataIndex:k,
        render:(v:string)=> k==='quality'?quality[v]:v || '—'}))}/>)}
  </Space>;
}

export function Opening() {
  const {scope,canAll,owners,warehouses,scopeGeneration}=useSession();
  if (!canAll(['stock.read','opening.post','approval.read'])) return null;
  const wh=warehouses.find(w=>w.id===scope.warehouseId);
  const owner=owners.find(o=>o.id===scope.ownerId);
  return <Card title="⑤ 老厂截止与期初建账">
    {wh && owner ? <Batch key={scopeGeneration} site={{warehouse_id:wh.id,owner_id:owner.id,warehouse:wh.code,owner:owner.code}}/>
      : <Alert message="建账前请选择一个仓库和一个货主。"/>}
  </Card>;
}

function Batch({site}:{site:Scope}) {
  const {token,session,canAll}=useSession();
  const [header,setHeader]=useState<Row>({});
  const [checked,setChecked]=useState(false);
  const [files,setFiles]=useState<Partial<Record<FileKind,Row[]>>>({});
  const [preview,setPreview]=useState<Source>();
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const [revision,refresh]=useState(0);
  const [page,setPage]=useState(1);
  const [requests,setRequests]=useState<{approvals:ApprovalSummary[];total:number}>();
  const trace=useCapabilityRead<{posted:boolean;receipt?:Receipt}>('CAP-OPEN-003',
    {warehouse_id:site.warehouse_id,owner_id:site.owner_id});
  const receipt=trace.data?.receipt;
  useEffect(()=>{
    let active=true;
    void listApprovals(token,{view:'mine',capability_id:key,limit:5,offset:(page-1)*5})
      .then(data=>{if(active) setRequests(data);})
      .catch(e=>{if(active){setRequests(undefined);setError(describeError(e));}});
    return ()=>{active=false;};
  },[token,page,revision]);

  function reload(){
    setError('');refresh(n=>n+1);void trace.reload();
  }
  async function read(kind:FileKind,file:File) {
    setBusy(true);setError('');setPreview(undefined);
    setFiles(f=>({...f,[kind]:undefined}));
    try {
      if(file.size>4*1024*1024) throw new Error('文件超过 4 MiB，请先核实全量范围。');
      const rows=parseFile(kind,new window.TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer()));
      setFiles(f=>({...f,[kind]:rows}));
    } catch(e){setError(e instanceof Error?e.message:'请检查文件格式及编码。');}
    finally{setBusy(false);}
  }
  async function verify(){
    if(!files.rows || !files.controls) return;
    const data={...header,...site,other_open:0,rows:files.rows,controls:files.controls};
    setBusy(true);setError('');setPreview(undefined);
    try{
      const response=await invokeRead<{digest:string}>(token,'CAP-OPEN-001',data);
      setPreview({...data,digest:response.result.digest});
    }catch(e){setError(describeError(e));}finally{setBusy(false);}
  }
  async function apply(){
    if(!preview) return;
    setBusy(true);
    try{
      await requestApproval(token,key,preview);
      setPreview(undefined);setChecked(false);setPage(1);reload();
      message.success('期初申请已登记，等待独立审批。');
    }catch(e){setError(describeError(e)+' 请先刷新核实本人申请。');}finally{setBusy(false);}
  }
  const missingFreeze=files.rows?.some(r=>r.freeze_ref) && !canAll(['count.write']);
  const missingOrder=files.rows?.some(r=>r.order_no) && !canAll(['outbound.read','outbound.allocate','outbound.reserve']);
  return <Space direction="vertical" style={{width:'100%'}}>
    <Button onClick={reload} loading={trace.loading}>刷新期初申请与回执</Button>
    {(error||trace.error) && <Alert type="error" message={error||trace.error}/>}
    {receipt && <>
      <Alert type="success" message="期初已建账，以下是截止事实，后续变动请查库存流水。"/>
      <div>执行人 {receipt.operator} · 审批人 {receipt.approved_by} · {receipt.observed} · {new Date(receipt.posted_at).toLocaleString()}</div>
      <OpeningFacts facts={receipt}/>
      <Table size="small" title={()=> '原始过账流水'} rowKey="line" dataSource={receipt.ledger}
        columns={[{title:'来源行',dataIndex:'line'},{title:'实存',dataIndex:'qty'},{title:'单位',dataIndex:'uom'}]}/>
    </>}
    {trace.data?.posted===false && <>
      <Alert type="warning" message="每仓每货主只可建账一次。先备份、演练恢复、停止旧写，核清在途和未完现场任务。放行前暂停新仓作业。"/>
      <div>使用 UTF-8 制表符文件，每表最多 2000 行。质量填可用、隔离或封锁，效期填年-月-日。无数量填 0，空列保留。控制数请从旧账独立取得。</div>
      {(['rows','controls'] as const).map(kind=><Space key={kind} wrap>
        <a download={titles[kind]+'.tsv'} href={'data:text/tab-separated-values;charset=utf-8,'+encodeURIComponent('\uFEFF'+template(kind)+'\r\n')}>下载{titles[kind]}模板</a>
        <input type="file" aria-label={titles[kind]+'文件'} disabled={busy} onChange={e=>{
          const file=e.target.files?.[0];e.target.value='';if(file) void read(kind,file);
        }}/>
        {files[kind] && <Tag>{files[kind]?.length} 行已读取</Tag>}
      </Space>)}
      <Space wrap>{Object.entries(fields).map(([k,label])=><label key={k}>{label}
        <Input disabled={busy} aria-label={label} maxLength={['source','snapshot','cutoff'].includes(k)?64:128}
          placeholder={k==='cutoff'?'2026-01-31T18:00:00+08:00':label} value={header[k]??''}
          onChange={e=>{setHeader({...header,[k]:e.target.value});setPreview(undefined);}}/>
      </label>)}</Space>
      <Checkbox disabled={busy} checked={checked} onChange={e=>{setChecked(e.target.checked);setPreview(undefined);}}>
        已核清其他未结责任，仅承接所列人工冻结和未拣销售预占
      </Checkbox>
      <Button loading={busy} disabled={!checked || !files.rows || !files.controls || Object.keys(fields).some(k=>!header[k]?.trim())}
        onClick={()=>void verify()}>预演期初建账</Button>
      {preview && <>
        <OpeningFacts facts={preview}/>
        <Alert type="info" message="控制数核对一致。最终还需核实装载、保护及原单实际分配。"/>
        {missingFreeze && <Alert message="承接冻结还需库存冻结权限。"/>}
        {missingOrder && <Alert message="承接预占还需出库查询、分配和预占权限。"/>}
        <Button type="primary" loading={busy} disabled={missingFreeze||missingOrder} onClick={()=>void apply()}>提交期初独立审批</Button>
      </>}
      {requests?.approvals.map(r=>r.owner_id===site.owner_id && r.warehouse_id===site.warehouse_id &&
        r.requested_by===session?.principal_id && r.subject && <Card size="small" key={r.approval_id}>
          <OpeningFacts facts={r.subject}/>
          <Tag>{{approved:'已批准',requested:'待审批',rejected:'已驳回',expired:'已过期',revoked:'已撤销',consumed:'已执行'}[r.status]??'请核实审批'}</Tag>
          {r.status==='approved' && <OperationForm capabilityId={key} approvalToken={r.approval_id} base={r.subject}
            title="确认期初建账" description={<OpeningFacts facts={r.subject}/>} buttonLabel="核清并建账" clearOnClose
            fields={[{name:'observed',label:'最终停写核对凭证',rules:[{required:true}]}]} onDone={reload}/>}
        </Card>)}
      {!!requests && requests.total>5 && <Pagination current={page} total={requests.total} pageSize={5} onChange={setPage} showSizeChanger={false}/>}
    </>}
  </Space>;
}
