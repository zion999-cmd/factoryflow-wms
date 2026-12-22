import { expect, it } from 'vitest';
import { complete, csv, display, type Result } from './metricBooks';

it('区分异常过账、工单下达与在办单据，导出文本不能变成公式', () => {
  expect(display('state', 'posted', 'loss')).toContain('待实物处置');
  expect(display('state', 'released', 'production')).toBe('已下达');
  expect(display('state', 'open', 'inbound')).toBe('进行中');
  expect(csv([['=1+1', '含,逗号']])).toContain('"\'=1+1","含,逗号"');
});

it('汇总摘要变化时终止整表打印或导出', async () => {
  const sample: Result = { dimensions: [], columns: {}, info: { title: '收货', source: '收货单',
    date: '到达', path: '/inbound', formula: '接收', version: 1 }, view: 'receipt', total: 2, rows: [{ actual: '5' }], snapshot: '1', since: 'a', until: 'b' };
  await expect(complete(sample, async offset => ({ ...sample, snapshot: offset ? '2' : '1' }))).rejects.toThrow();
  expect(await complete(sample, async () => sample)).toHaveLength(2);
});

it('载具动作与容器原码分开显示', () => {
  expect(display('category', 'move', 'carrier')).toBe('位置变化');
  expect(display('stage', 'move', 'carrier')).toBe('move');
  expect(display('state', 'available', 'carrier_pool')).toBe('空闲');
});
