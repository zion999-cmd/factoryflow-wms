import { Alert, Button, Card, Descriptions, Input, List, Radio, Space, Typography } from 'antd';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useSession } from '../../app/session-context';
import { describeError } from '../../api/errors';
import { useSubmission } from '../../api/submission';
import { previewTemplate, type Encoding, type OperatingMode, type OnboardingTemplate,
  type SiteProfile, type TemplatePreview, type WarehouseCheckReport } from '../../api/config';

const modes = {standalone:'独立运行',integrated:'企业集成',automation:'自动化协同'};
const encodings = {raw:'原库位码',warehouse:'带仓库标识'};
type Props = {report:WarehouseCheckReport;templates:OnboardingTemplate[];selected:OnboardingTemplate;
  mode:string|null;canApply:boolean;reload:()=>Promise<void>;page:number;turn:(n:number)=>void};

export function SiteProfileCard({report,selected,mode,canApply,templates,reload,page,turn}:Props) {
  const {session,token}=useSession();
  const {write}=useSubmission();
  const {profile:active,profile_history:history,warehouse}=report;
  const initial=(Object.keys(modes) as OperatingMode[]).find(key=>modes[key]===mode);
  const [operating,chooseMode]=useState<OperatingMode>(initial??active.mode??'standalone');
  const [encoding,chooseEncoding]=useState<Encoding>(active.encoding);
  const [reason,setReason]=useState('');
  const [preview,setPreview]=useState<TemplatePreview>();
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const impact=preview?.inputs?.profile;
  const pending={mode:operating,encoding,reason,expected_version:active.version};
  const changed=active.mode!==operating||active.encoding!==encoding||active.template!==selected.code;
  function describe(row:SiteProfile) {
    return row.version===0?'未发布 · 默认原库位码':
      ['第 '+row.version+' 版',templates.find(t=>t.code===row.template)?.name??'历史模板',
        row.mode?modes[row.mode]:'未指定',encodings[row.encoding]].join(' · ');
  }
  function clear(){setPreview(undefined);setError('');}
  async function submit(apply:boolean) {
    if(!token||busy) return;
    setBusy(true);setError('');
    try {
      if(!apply) {
        setPreview(undefined);
        const response=await previewTemplate(token,selected.code,warehouse.id,[],pending);
        setPreview(response.result);return;
      }
      if(!preview||!impact||preview.conflicts.length) return;
      const result=await write('CAP-CFG-006',{template_code:selected.code,warehouse_id:warehouse.id,
        expected_digest:preview.digest,area_codes:[],profile:pending});
      setPreview(undefined);
      if(result.kind==='done') {
        if(page>1) turn(1); else await reload();
      } else if(result.kind==='refused') setError(describeError(result.error));
      else setError('发布结果待核实，请查原提交并重新检查实施档案。');
    } catch(cause) {setError(describeError(cause));}
    finally {setBusy(false);}
  }
  return <Card title="仓库实施档案" size="small" style={{marginBottom:12}}>
    <Space direction="vertical" style={{width:'100%'}} size="middle">
      <Typography.Text strong>当前生效 · {describe(active)}</Typography.Text>
      <Typography.Text>选择上方模板后，可单独发布实施档案。此处不创建或删除功能区，不更改库存、权限或数据权威归属。</Typography.Text>
      <Descriptions size="small" column={1} bordered items={[
        {key:'name',label:'选用模板',children:selected.name},
        {key:'operation',label:'运行模式',children:
          <Radio.Group disabled={busy} value={operating} onChange={e=>{clear();chooseMode(e.target.value);}}
            options={Object.entries(modes).map(([value,label])=>({value,label}))}/>},
        {key:'encoding',label:'设计器库位条码',children:
          <Radio.Group disabled={busy} value={encoding} onChange={e=>{clear();chooseEncoding(e.target.value);}}
            options={Object.entries(encodings).map(([value,label])=>({value,label}))}/>},
      ]}/>
      {operating!=='standalone'&&<Alert type="info" showIcon
        message={operating==='automation'?'核对任务交接、设备反馈与人工接管方式。':'核对外部身份、映射与业务权威归属。'}
        description={session?.permissions.includes('integration.read')?
          <Link to="/integration">{modes[operating]} · 核对映射及服务身份</Link>:'请联系集成管理员核实接入状态。'}/>}
      <Typography.Text type="secondary">带仓库标识可区分不同仓库的同名库位。已打印原库位码仍按当前仓库核对，请先确认选仓。</Typography.Text>
      <Input placeholder="实施档案变更理由" disabled={busy} maxLength={255} value={reason}
        onChange={e=>{setReason(e.target.value);clear();}}/>
      <Button disabled={busy||!changed||!reason.trim()} onClick={()=>void submit(false)}>预览实施档案</Button>
      {error&&<Alert type="error" showIcon message={error}/>}
      {impact&&<Card size="small" title="发布影响">
        <p>{warehouse.name} · {selected.name} · {modes[operating]} · {encodings[encoding]}</p>
        <p>本仓 {impact.labels.total} 个启用库位，{impact.labels.invalid} 个标签不兼容。</p>
        {impact.labels.sample&&<p style={{overflowWrap:'anywhere'}}>扫码内容示例 · {impact.labels.sample}</p>}
        {!!impact.labels.invalid&&<Alert type="error" message={'请先核对库位编码和登记条码 · '+impact.labels.examples.join('、')}/>}
        <Button type="primary" disabled={busy||!canApply||!!preview?.conflicts.length}
          onClick={()=>void submit(true)}>确认发布实施档案</Button>
        {!canApply&&<p>发布需要全局配置与主数据写入权限。</p>}
      </Card>}
      <List size="small" header="档案发布记录" locale={{emptyText:'尚无发布记录'}} dataSource={history.rows}
        renderItem={r=><List.Item>{new Date(r.at).toLocaleString()} · {describe(r)} · {r.reason}</List.Item>}/>
      {(page>1||history.more)&&<Space>
        <Button disabled={busy||page===1} onClick={()=>turn(page-1)}>上一页档案</Button>
        <Button disabled={busy||!history.more} onClick={()=>turn(page+1)}>下一页档案</Button>
      </Space>}
    </Space>
  </Card>;
}
