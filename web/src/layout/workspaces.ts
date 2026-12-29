import {NAV_ITEMS,type NavItem} from '../app/navigation';

// One order for keyboard navigation and the full menu. Permissions stay on the route definitions.
const sections = [
  ['当班工作','dashboard tasks alerts approvals'],
  ['库存与资源','inventory strategy'],
  ['收货与质检','inbound inspection putaway'],
  ['出库与逆向','outbound reverse'],
  ['库内与生产','operations production'],
  ['质量与盘点','incidents counting'],
  ['分析与追溯','reports events'],
  ['流程与集成','flows integration'],
  ['基础配置','configuration masterdata designer definitions quality-rules partners onboarding'],
  ['系统管理','admin'],
] as const;

const targets:NavItem[]=[...NAV_ITEMS,
  {key:'events',label:'业务事件中心',permission:'stock.read',path:'/reports?view=events',group:'intelligence'},
  {key:'flows',label:'企业流程',permission:'config.manage',path:'/config/flows',group:'configuration'},
];

export function workspaces(permissions:string[],globalScope:boolean,filter=''){
  const words=filter.trim().toLocaleLowerCase().split(/\s+/);
  const visible=targets.filter(item=>(item.key!=='flows'||globalScope)&&
    (!item.permission||[item.permission,...(item.anyPermission??[])].some(p=>permissions.includes(p))));
  return sections.map(([label,order])=>({
    label,
    items:order.split(' ').flatMap(key=>visible.filter(item=>
      item.key===key && words.every(word=>(label+' '+item.label).toLowerCase().includes(word)))),
  })).filter(group=>group.items.length);
}
