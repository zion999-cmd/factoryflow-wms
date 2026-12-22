import { expect, it } from 'vitest';
import { reportRange } from './reportRange';

it('按实取数导出两万行以外的单据，跨来源可同号', async () => {
  const rows = await reportRange('documents', 20003, async (offset, limit) => ({
    kind: 'documents', total: 20003, offset,
    rows: Array.from({ length: Math.min(limit - 1, 20003 - offset) }, (_, i) => ({
      kind: (offset + i) % 2 ? 'receipt' : 'inbound_order', document_id: Math.floor((offset + i) / 2) + 1,
    })),
  }));
  expect(rows).toHaveLength(20003);
  expect(rows.at(-1)?.document_id).toBe(10002);
});

it('行重叠、截断、总数变化、越页和读取失败均不返回局部结果', async () => {
  for (const second of [{ rows: [] }, { total: 3 }, { offset: 0 }, { rows: [{ id: 1 }] }]) {
    await expect(reportRange('ledger', 2, async offset => ({
      kind: 'ledger', total: 2, rows: [{ id: offset + 1 }], offset, ...(offset ? second : {}),
    }))).rejects.toThrow();
  }
  await expect(reportRange('tasks', 2, async () => { throw new Error('offline'); })).rejects.toThrow();
});
