import {expect,it} from 'vitest';
import {headings,perUnit,point,type Spec} from './definition';
it('keeps units and null keys distinct across pivot and drill',()=>{
  const rows=[{unit:'KG',hu:null},{unit:'EA',hu:'A'},{unit:'KG',hu:'A'}];
  expect(perUnit(rows)).toEqual([['KG',[rows[0],rows[2]]],['EA',[rows[1]]]]);
  expect(point(rows[0]!,['hu'])).toEqual({unit:'KG',hu:null});
  const design:Spec={topic:'balance',view:'pivot',groups:['lot','hu'],columns:['on_hand'],filters:[],aliases:{}};
  expect(headings(design)).toEqual(['lot','hu','on_hand','unit']);
});
