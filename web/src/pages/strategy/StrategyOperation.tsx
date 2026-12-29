import { Alert, Descriptions, Modal, Space, message } from 'antd';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { invokeRead } from '../../api/commands';
import { describeError } from '../../api/errors';
import { useSubmission } from '../../api/submission';
import type { StrategyImpact } from '../../api/types';
import { useSession } from '../../app/session-context';
import { ApprovalAction } from '../../components/console/ApprovalAction';
import { OperationForm, type OperationFormProps } from '../../components/console/OperationForm';
import { weightLabels } from './weights';

type Preview = {impact:StrategyImpact; rule_version:number; impact_digest:string};
type Data = Record<string,unknown>;

export function StrategyFacts({impact}:{impact:StrategyImpact}) {
  const {warehouse,owner,before,after}=impact;
  function describe(state:StrategyImpact['after']) {
    const changes = state.weights
      ? Object.entries(state.weights).map(([key,v])=>weightLabels[key]+' '+v).join('、')
      : '上架优先区 '+(state.putaway_zone?.code??'沿用排序')+'，拣选优先区 '+(state.pick_zone?.code??'沿用排序');
    return '版本 '+(state.version??0)+' · '+(state.enabled?'启用':'未启用')+' · '+changes;
  }
  return <Descriptions size="small" column={1} title={after.sku?'物料路由 · '+after.sku:'上架评分'}>
    <Descriptions.Item label="适用范围">仓库 {warehouse} · 货主 {owner}</Descriptions.Item>
    <Descriptions.Item label="变更前">{describe(before)}</Descriptions.Item>
    <Descriptions.Item label="发布后">{describe(after)}</Descriptions.Item>
    <Descriptions.Item label="影响">仅影响后续{after.sku?'上架与销售分配':'上架候选排序'}。
      不改既有任务、分配和库存，仍核实物理限制。审批流程版本 {impact.rule_version}。</Descriptions.Item>
  </Descriptions>;
}

export function StrategyOperation(props:OperationFormProps) {
  const {token}=useSession();
  const {write,busy}=useSubmission();
  const [review,setReview]=useState<{payload:Data;impact:StrategyImpact}>();
  const [error,setError]=useState('');
  async function preview(change:Data) {
    const {warehouse_id,owner_id}=change;
    const {result}=await invokeRead<Preview>(token,'CAP-RES-013',{warehouse_id,owner_id,action:'preview_change',change});
    const {impact,rule_version,impact_digest}=result;
    const payload={...change,rule_version,impact_digest};
    if (rule_version===0) return payload;
    setError('');
    setReview({payload,impact});
    return null;
  }
  async function publish(approvalToken:string,payload:Data) {
    const result=await write(props.capabilityId,payload,{approvalToken});
    if (result.kind==='done') {
      message.success('仓储策略已正式发布');
      setReview(undefined);
      props.onDone?.(result.record.result);
    } else if(result.kind==='refused') setError(describeError(result.error));
    else if(result.kind==='unknown') setError('发布结果待核实，请回读原命令或原申请，勿重新申请。');
  }
  return <>
    <OperationForm {...props} preview={preview}/>
    {review && <Modal title="仓储策略变更预览" open footer={null} closable={!busy}
        maskClosable={false} keyboard={!busy} onCancel={()=>setReview(undefined)}>
      <Space direction="vertical" style={{width:'100%'}}>
        <StrategyFacts impact={review.impact}/>
        <ApprovalAction capabilityId={props.capabilityId} payload={review.payload}
          label="提交独立审批" executeLabel="正式发布策略" onExecute={publish}/>
        {error && <Alert type="error" message={error}/>}
        <Link to="/approvals">审批后可在本人申请中按原方案发布</Link>
      </Space>
    </Modal>}
  </>;
}
