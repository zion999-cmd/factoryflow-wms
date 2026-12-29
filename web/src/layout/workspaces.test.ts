import {expect,it} from 'vitest';
import {NAV_ITEMS} from '../app/navigation';
import {workspaces} from './workspaces';

it('covers every original destination once and keeps flow administration global',()=>{
  const permissions=NAV_ITEMS.flatMap(i=>i.permission?[i.permission]:[]).concat('config.manage');
  const keys=workspaces(permissions,true).flatMap(g=>g.items.map(i=>i.key));
  expect(keys.sort()).toEqual([...NAV_ITEMS.map(i=>i.key),'flows','events'].sort());
  expect(workspaces(permissions,false,'企业流程')).toEqual([]);
  expect(workspaces(['count.execute'],false,'盘点').flatMap(g=>g.items.map(i=>i.key))).toEqual(['counting']);
  expect(workspaces(['count.execute'],false,'配置')).toEqual([]);
});
