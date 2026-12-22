import { expect, test } from 'vitest';
import { csvCell, fullRange, renderFact, type Result } from './historyFacts';

const row = { product_id: 1, sku: '带引号"物料' };
const base: Result = { view: 'sku', total: 2, rows: [row], since: 'start', until: 'end', snapshot: 's' };

test('跨页导出仅接受完整且未变化的筛选结果', async () => {
  expect(await fullRange(base, async offset => ({ ...base, rows: [{ ...row, product_id: offset + 1 }] })))
    .toEqual([row, { ...row, product_id: 2 }]);
  for (const changed of [{ snapshot: 'new' }, { rows: [] }, { total: 1 }, { until: 'later' }]) {
    await expect(fullRange(base, async () => ({ ...base, ...changed }))).rejects.toThrow('重新查询');
  }
});

test('数量的未知和零、导出文本和负数不混淆', () => {
  expect(renderFact(row, 'closing')).toBe('未知');
  expect(renderFact({ ...row, closing: '0' }, 'closing')).toBe('0');
  expect(csvCell(row.sku)).toBe('"带引号""物料"');
  expect(csvCell(' =test')).toBe('"\' =test"');
  expect(csvCell('-13.0000')).toBe('"-13.0000"');
});

test('效期未知、实物散件与容器信息不完整分别显示', () => {
  expect(renderFact(row, 'remaining')).toBe('未知');
  expect(renderFact({ ...row, remaining: 0 }, 'remaining')).toBe('0');
  expect(renderFact({ ...row, loose: true }, 'hu')).toBe('散件');
  expect(renderFact({ ...row, loose: false }, 'hu')).toBe('待核实');
  expect(renderFact({ ...row, carrier_status: 'occupied' }, 'carrier_status')).toBe('占用');
  expect(renderFact({ ...row, activity_state: 'inactive' }, 'activity_state')).toBe('核查呆滞');
});
