import {useState} from 'react';
import {useCapabilityRead} from '../../../components/console/useCapabilityRead';
import {useSubmission} from '../../../api/submission';
import {describeError} from '../../../api/errors';

export type Scope={warehouse_id:number;owner_id:number;side:string;partner_id:number};
export type Rule={title:string;rule_id:number;version:number;policy:Policy;actor:string;at:string};
export type Policy={same_lines:boolean;same_items:boolean;columns:Record<string,string>;events?:Record<string,string>;
  items:Record<string,string>[];lines:Record<string,string>[]};
export type Summary={counts:Record<string,number>;external_until:string;internal_until:string;internal_rows:number;source_rows:number;excluded:number;digest:string};
export type Batch=Summary&{title:string;batch_id:number;version:number;filename:string;actor:string;at:string;
  source_sha256:string;review?:{actor:string;decision:string;opinion:string;at:string}};
export type Fields=Record<string,unknown>;
export type Reply<T>={data:T};
export type Page<T>={rows:T[];more:boolean};
export const READ='CAP-RPT-026';
export const columns={event_id:'唯一事件号',at:'业务时间',event:'业务类型',doc:'订单号',line:'行号',sku:'物料',uom:'单位',qty:'数量'};
export const events={order:'原始订单',delivery:'收发实绩',return:'退货',reverse_delivery:'收发冲销',reverse_return:'退货冲销'};
export const labels:Record<string,string>={matched:'相符',different:'数量差异',internal_only:'缺少外部记录',external_only:'未匹配原单行',duplicate:'重复事件号',uncertain:'待人工核实'};
export const date=(s:string)=>new Date(s).toLocaleString();
export const decision=(b:Batch)=>b.review?(b.review.decision==='confirmed'?'核对一致':'已登记异议'):'待复核';
export function useRead<T>(fields:Fields|null){
  const query=useCapabilityRead<Reply<T>>(READ,fields);
  return {...query,data:query.loading?undefined:query.data?.data};
}
export function useCommit(done:()=>void){
  const {write}=useSubmission();
  const [busy,wait]=useState(false);
  const [error,fail]=useState('');
  async function commit(fields:Fields){
    if(busy)return;
    fail('');wait(true);
    try{
      const result=await write(fields.action==='review'?'CAP-RPT-028':'CAP-RPT-027',fields);
      if(result.kind==='done')done();
      else fail(result.kind==='refused'?describeError(result.error):'请先到提交记录核实结果，避免重复提交。');
    }catch(e){fail(describeError(e))}finally{wait(false)}
  }
  return {busy,error,commit};
}
