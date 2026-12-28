import { expect, type Page } from '@playwright/test';
import { PASSWORD } from './console';

export async function signInAs(page: Page, code: string) {
  const response = await page.request.post('/v1/auth/login', {data: {code, password:PASSWORD}});
  expect(response.status()).toBe(200);
  return (await response.json()).access_token as string;
}

/** Only the expected, fully specified sensitive test setup request may be approved. */
export async function reviewed(page: Page, auth: string, path: string,
  data: Record<string,unknown>, target: string, action: 'grant'|'delegate') {
  const headers={authorization:'Bearer ' + auth};
  const send = ()=>page.request.post('/v1/admin/'+path, {headers,data});
  const first=await send();
  if(first.status()===409){
    const url='/v1/admin/access-reviews';
    const list=await page.request.get(url,{headers});
    expect(list.status()).toBe(200);
    const items=(await list.json()).items.filter((r: {status:string;change:{target:string;action:string}})=>
      r.status==='requested' && r.change.target===target && r.change.action===action);
    expect(items).toHaveLength(1);
    const row=items[0];
    if(action==='grant') expect(row.change.role).toBe(data.role_code);
    else expect(row.change.delegator).toBe(data.delegator_code);
    const reviewer=await signInAs(page,'e2e-reviewer');
    const decision=await page.request.post(url+'/'+row.id+'/decide',{
      headers:{authorization:'Bearer '+reviewer}, data:{approve:true,note:'独立核准本次测试岗位'}});
    expect(decision.status()).toBe(200);
    expect((await send()).status()).toBe(200);
  } else expect(first.status()).toBe(200);
}
