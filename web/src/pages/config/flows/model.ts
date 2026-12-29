import { invokeRead } from '../../../api/commands';

export const topics = {opening:'期初建账',strategy:'仓储策略发布',adjust:'盘点差异调整',scrap:'库存报废',access:'敏感授权复核',receipt:'收货后续'};
export type Topic=keyof typeof topics;
export const kinds = {start:'开始',approval:'独立审批',manual:'人工核实',decision:'条件分支',notify:'业务通知',execute:'业务执行',suggest:'作业建议',wait:'等待事件',end:'结束'};
export type Kind=keyof typeof kinds;
export const labels:Record<string,string>={
  warehouse:'仓库',owner:'货主',category:'物料分类',qty:'数量',unit:'数量单位',variance:'差异方向',weight_kg:'重量（千克）',
  policy:'策略类型',set_route:'物料路由',set_config:'上架评分',risk:'风险等级',state:'差异状态',quality:'收货质量',inspection:'需要检验',change:'授权变更',
  gain:'盘盈',loss:'盘亏',AVAILABLE:'可用',QUARANTINE:'待检',BLOCKED:'质量冻结',high:'高风险',standard:'一般',
  open:'待复核',reviewed:'已复核',approved:'已批准',rejected:'已驳回',closed:'已关闭',superseded:'已替代',
  grant:'授予角色',edit:'修改角色',scope:'扩大范围',enable:'启用角色',reset:'重置人员密码',activate:'启用人员',
  rotate:'轮换凭证',delegate:'建立委托',stored:'上架完成',investigated:'异常调查完成',inspected:'检验完成',
  inspect:'质量检验',putaway:'上架作业',exception:'处理异常',consumed:'原凭证消费',next:'下一步',yes:'满足',no:'不满足',
  eq:'等于',ge:'不小于',le:'不大于',lt:'小于',gt:'大于',draft:'草稿',published:'已发布',retired:'已停用',
};
export const options=(keys:string[])=>keys.map(value=>({value,label:labels[value]}));
export type Fact=string|boolean;
export type Condition={field:string; op:string; value:Fact; unit?:string};
export type Seat={role_id:number;person_id?:number;backup_id?:number};
export type Step={id:string;kind:Kind;title:string;x:number;y:number;target?:string;
  condition?:Condition;seats?:Seat[];join?:'any'|'all';minutes?:number};
export type Graph={nodes:Step[];edges:{from:string;port:string;to:string}[]};
export type Revision={version:number;state:string;at:string;reason:string;actor:string};
export type Definition=Revision & {graph:Graph};
export type Data={version:number; template:Graph;active?:Definition;current?:Definition;fields:string[];
  enums:Record<string,string[]>;rows:Revision[];more:boolean};
export type Preview={digest:string;in_flight:number;changes:{added:string[];removed:string[];changed:string[];rewired:boolean}};
export async function read<T>(token:string|null, topic:Topic, action:string, input:Record<string,unknown>,signal?:AbortSignal) {
  return (await invokeRead<T>(token,'CAP-DOC-005',{action,topic,...input},{signal})).result;
}
export const ports=(n:Step)=>n.kind==='decision'?['yes','no']:n.kind==='end'?[]:['next'];
export function connect(g:Graph,from:string,port:string,to?:string):Graph {
  const edges=g.edges.filter(e=>e.from!==from||e.port!==port);
  return {...g,edges:to?[...edges,{from,port,to}]:edges};
}
export function insert(g:Graph,from:Step,n:Step):Graph {
  const port=ports(from)[0];
  let result={...g,nodes:[...g.nodes,n]};
  if (!port) return result;
  const old=g.edges.find(e=>e.from===from.id&&e.port===port);
  result=connect(result,from.id,port,n.id);
  if(old) result=connect(result,n.id,ports(n)[0]!,old.to);
  return result;
}
