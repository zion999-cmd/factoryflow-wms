import { beforeEach, expect, it, vi } from 'vitest';
import { discoverCapabilities } from './client';

const request = vi.hoisted(() => vi.fn());
vi.mock('./http', () => ({request}));
beforeEach(() => { request.mockReset(); });
const page = (total:number, ...ids:number[]) => ({data:{
  total, capabilities:ids.map(i => ({capability_id:'item-'+i})),
}});

it('按返回条数继续读取授权能力，不截断第 201 项', async () => {
  request.mockResolvedValueOnce(page(201,...Array.from({length:200},(_,i)=>i)))
    .mockResolvedValueOnce(page(201,200));
  const rows = await discoverCapabilities('actor');
  expect(rows).toHaveLength(201);
  expect(rows[200]?.capability_id).toBe('item-200');
  expect(request).toHaveBeenLastCalledWith('/v1/capabilities?limit=200&offset=200',{token:'actor'});
});

it('分页中授权总数变化、重复或提前结束时不交付半份目录', async () => {
  for (const end of [page(1,2),page(2,1),page(2)]) {
    request.mockResolvedValueOnce(page(2,1)).mockResolvedValueOnce(end);
    await expect(discoverCapabilities('actor')).rejects.toThrow('请刷新');
  }
});
