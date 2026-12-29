import {it,expect} from 'vitest';
import {complete,csv,fields,type Result,type Entry} from './eventFacts';

const meta={topic:'stock',warehouse_id:1,owner_id:2,total:2,signature:'A',offset:0,has_more:true};
function page(offset:number,extra:Partial<Result['result']>={}):Result{
  return {result:{...meta,has_more:!offset,offset,...extra},rows:[{
    source:'stock_ledger',parent_key:null,chain:'local',task:null,identity_id:1,hu:null,occurred_at:'2026-01-01T01:01:01Z',
    recorded_at:null,actor:null,actor_type:null,delegated_by:null,executor:null,operation:null,command_ref:null,duty:'库存过账',
    event_key:String(offset),document:'=3+5',title:'实际过账',detail:{change:'-0.7001',batch:'000195',unit:'kg',ledger_id:83}
  } as Entry]};
}
it('导出全范围，保留带符号流水与批号，转义公式并隐藏内部键',async()=>{
  const rows=await complete(meta,async n=>page(n));
  expect(rows.length).toBe(2);
  expect(csv(rows)).toContain("'=3+5");
  expect(fields(rows[0]!)).toEqual([['流水增减','-0.7001'],['批次','000195'],['单位','kg']]);
});
it('中途改版、范围变化、缺页和重复页一律拒绝',async()=>{
  for(const change of [{signature:'B'},{total:3},{owner_id:3},{warehouse_id:2},{has_more:true}]){
    await expect(complete(meta,async n=>page(n,n?change:{}))).rejects.toThrow();
  }
  await expect(complete(meta,async n=>({...page(n),rows:[]}))).rejects.toThrow();
  await expect(complete(meta,async n=>({...page(n),rows:page(0).rows}))).rejects.toThrow('重复');
});
