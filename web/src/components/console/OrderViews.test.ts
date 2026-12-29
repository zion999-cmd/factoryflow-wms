import {expect,it} from 'vitest';
import {savedView} from './OrderViews';

it('only restores current whitelisted sort, state and optional columns',()=>{
  const read=(input:unknown)=>savedView(JSON.stringify(input),['open'],['单据类型']);
  const data={sort:'number',states:['open'],hidden:['单据类型']};
  expect(read({...data,warehouse_id:11,search:'other'})).toEqual(data);
  expect(read({...data,sort:'raw'})).toBeNull();
  expect(read({...data,hidden:['单号']})).toBeNull();
  expect(read({...data,states:['old-state']})).toBeNull();
  expect(read(false)).toBeNull();
});
