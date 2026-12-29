import { movement,csvCell } from './historyFacts';
import { stateLabel } from '../../components/StatusTag';

export const topics = [
  {value:'stock',label:'库存与补偿',needs:[]},
  {value:'inbound',label:'入库上架',needs:['task.read','inbound.read']},
  {value:'production',label:'生产供退料',needs:['task.read','production.read','inbound.read']},
  {value:'outbound',label:'拣货包装发运',needs:['task.read','outbound.read']},
  {value:'counting',label:'盘点调整',needs:['count.read']},
  {value:'incident',label:'异常处置',needs:['incident.read']},
  {value:'strategy',label:'策略与执行',needs:['task.read','outbound.read']},
  ...([['production','生产','production.read'],['supply','供应','inbound.read'],['snapshot','库存','stock.read'],['device','设备','task.read']] as const)
    .flatMap(([kind,name,right])=>[
      {value:'messages_'+kind,label:name+'消息',needs:['integration.read',right]},
      {value:'releases_'+kind,label:name+'消息与发布',needs:['integration.read','integration.configure',right]},
    ]),
  {value:'approval',label:'业务审批',needs:['approval.read']},
];
export type Entry={
  source:string;event_key:string;parent_key:string|null;chain:string;document:string;title:string;task:string|null;
  identity_id:number|null;hu:string|null;occurred_at:string;recorded_at:string|null;actor:string|null;
  actor_type:string|null;delegated_by:string|null;executor:string|null;operation:string|null;
  command_ref:string|null;duty:string;detail:Record<string,string|number|boolean>;
};
export type Result={rows:Entry[];result:{topic:string;warehouse_id:number;owner_id:number;total:number;signature:string|null;offset:number;has_more:boolean}};

const labels:Record<string,string>={
  current:'当前状态',responsible:'当前责任人',receipt:'收货单',actual:'业务实绩',unit:'单位',accepted:'接收量',
  step:'操作',method:'方式',evidence:'现场凭证',quality:'质量',version:'版本',node:'流程节点',reason:'依据',
  sku:'物料',batch:'批次',serial:'序列号',place:'库位',movement:'库存事务',change:'流水增减',portion:'业务份额',
  issued:'实际扣账量',custody:'线边责任',number:'关联单据',container:'包装',category:'类型',previous:'原质量',
  book:'账面',round:'盘点轮次',difference:'差异',message:'消息号',revision:'修订',demand:'统一需求',authority:'来源责任',
  attempts:'处理次数',result:'处理结果',delivered:'投递时间',confirmed:'确认时间',enabled:'启用',digest:'版本摘要',
  route:'路由版本',score:'评分版本',zone:'库区',published:'发布时间',delegate:'委托人',posting:'过账凭证',
};
const values:Record<string,string>={
  authority:'权威来源',reference:'参照来源',wms:'仓库管理',mes:'制造系统管理',manual:'人工核对',
  prepare:'备料',deliver:'送达',consume:'消耗',return:'退回',handover:'交接',withdraw:'撤回',
  start:'开始',notify:'通知',wait:'等待',approve:'批准',reject:'驳回',repack:'换装判定',package:'实际换装',
  close:'关闭',post:'过账',confirm:'确认',investigate:'调查',release:'放行',released:'已放行',consumed:'已核销',
  AVAILABLE:'可用',QUARANTINE:'隔离',BLOCKED:'冻结',REJECTED:'拒收',production:'生产需求',supply:'供应',
  user:'人员',service:'外部服务',agent:'受委托助手',device:'设备',production_supply:'生产送料',
  load:'装箱',unload:'撤装',load_picked:'装箱',unload_picked:'撤装',create:'新建',scan:'扫码',
};
export function display(k:string,v:string|number|boolean) {
  if(typeof v==='boolean')return v?'是':'否';
  if(['step','movement','actor_type','quality','previous','custody','authority','method','category'].includes(k))
    return values[String(v)]??movement[String(v)]??String(v);
  if(k==='current'||k==='result')return stateLabel(String(v));
  return String(v);
}
export function fields(row:Entry):[string,string][] {
  return Object.entries(row.detail).filter(([k])=>Object.hasOwn(labels,k))
    .map(([k,v])=>[labels[k]!,display(k,v)]);
}
export function evidence(row:Entry) {
  return fields(row).map(([key,value])=>key+' '+value).join(' · ');
}
export async function complete(initial:Result['result'],read:(offset:number)=>Promise<Result>) {
  const seen=new Set<string>();
  const rows:Entry[]=[];
  while(rows.length<initial.total){
    const {rows:batch,result}=await read(rows.length);
    if(!initial.signature||initial.signature!==result.signature||initial.total!==result.total||
        initial.topic!==result.topic||initial.warehouse_id!==result.warehouse_id||initial.owner_id!==result.owner_id||
        result.offset!==rows.length||!batch.length||batch.length+rows.length>initial.total||
        result.has_more!==(batch.length+rows.length<initial.total))
      throw Error('查询结果已变化，请刷新后重新导出。');
    for(const item of batch){
      if(seen.has(item.event_key))throw Error('发生重复，请刷新后重新导出。');
      seen.add(item.event_key);rows.push(item);
    }
  }
  return rows;
}
export function csv(rows:Entry[]) {
  return '\ufeff'+[['发生时间','记录时间','业务对象','事件','岗位职责','执行人','委托人','任务','容器','凭证及结果'],
    ...rows.map(r=>[r.occurred_at,r.recorded_at,r.document,r.title,r.duty,r.actor,r.delegated_by,r.task,r.hu,evidence(r)])]
    .map(row=>row.map(v=>csvCell(v??'未知')).join(',')).join('\r\n');
}
