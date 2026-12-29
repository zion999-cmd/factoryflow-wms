import { stateLabel,kindLabel } from '../../../components/StatusTag';
import { movement } from '../historyFacts';
import { display } from '../metricBooks';

export const queryKey = 'CAP-RPT-023';
export type Dataset = {
  topic: string; title: string; source: string; date: string; formula: string; path: string;
  labels: Record<string, string>; dimensions: string[]; measures: string[]; permissions: string[];
};
export type Condition = { field: string; op: string; value: string };
export type View = 'detail' | 'summary' | 'pivot' | 'line' | 'bar';
export type Spec = {
  topic: string; view: View; columns: string[]; groups: string[];
  filters: Condition[]; sort?: string; descending?: boolean; aliases: Record<string, string>;
};
export type Row = Record<string,string|null>;
export type Report = {
  snapshot:string; rows:Row[]; matched:number; total:number; file?:string;
  columns:Record<string,string>; order:string[]; info:Dataset; as_of:string;
};
export type Input = { warehouse_id:number; owner_id:number; design:Spec; since?:string; until?:string };
export function preset(d:Dataset, view:View='detail'):Spec {
  const grouped=view!=='detail';
  const groups=d.dimensions.slice(0,view==='pivot'?2:grouped?1:0);
  const columns=grouped?d.measures.slice(0,view==='summary'?d.measures.length:1)
    :Object.keys(d.labels).filter(k=>k!=='records'&&k!=='unit');
  return {topic:d.topic, view, columns, groups, filters:[], aliases:{}};
}
export function headings(s:Spec) { return [...s.groups,...s.columns,'unit']; }
const steps:Record<string,string>={prepare:'备料',deliver:'送达',handover:'交接',consume:'消耗',return:'退料',withdraw:'撤回'};
const kinds:Record<string,string>={check:'核验',label:'贴标',bundle:'组合包装',repack:'换装',vas:'增值作业',pallet:'托盘',box:'箱'};
export function cell(topic:string,k:string,v:string|null|undefined) {
  if(v==null)return '未知';
  if(['transit','lot_blocked','known'].includes(k))return v==='True'?'是':'否';
  if(k==='kind')return kinds[v]??kindLabel(v);
  if(k==='step')return steps[v]??v;
  if(k==='item_state'||k==='line_state')return v==='counted'?'已实盘':stateLabel(v);
  if(k==='custody')return v==='wms'?'仓管线边':v==='mes'?'制造接管':'未知';
  if(k==='movement_type')return movement[v]??v;
  if(k==='category'&&['balance','sku','flow','position','consume'].includes(topic))return v;
  return display(k,v,topic);
}
export function perUnit(rows:Row[]) {
  const byUnit=new Map<string,Row[]>();
  for(const row of rows){
    const unit=row.unit??'未知单位';
    if(!byUnit.has(unit))byUnit.set(unit,[]);
    byUnit.get(unit)!.push(row);
  }
  return [...byUnit];
}
export function point(row:Row, groups:string[]) {
  return Object.fromEntries([...groups,'unit'].map(k=>[k,row[k]??null]));
}
export function saveFile(name:string, format:'csv'|'xlsx', data:string){
  const bytes=Uint8Array.from(atob(data),s=>s.charCodeAt(0));
  const a=document.createElement('a');
  a.href=URL.createObjectURL(new Blob([bytes]));
  a.download=name+'.'+format;
  a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),1000);
}
