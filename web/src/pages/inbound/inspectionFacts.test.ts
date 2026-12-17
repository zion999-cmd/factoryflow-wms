import { expect, it } from 'vitest';
import { inspectionBody, inspectionText } from './inspectionFacts';

it('只提交已选方式的参数，检验凭据与数量保持原文', () => {
  const fields = { method: 'fixed', qty: '1.1000', sampled: '0.2', defective: '0', decision: 'pass',
    report: 'Q1', reason: '符合要求', fixed: '0.2', percent: '10' };
  expect(inspectionBody(fields)).toEqual({ qty: '1.1000', approve: true, reason: '符合要求',
    inspection: { method: 'fixed', value: '0.2', sampled: '0.2', defective: '0', report: 'Q1' } });
  expect(inspectionBody({ ...fields, method: 'full' }).inspection).not.toHaveProperty('value');
  expect(inspectionBody({ ...fields, decision: 'block' }).approve).toBe(false);
});

it('保留未知历史，按服务器实际记录展示应检量', () => {
  expect(inspectionText(null)).toBe('未登记抽样');
  expect(inspectionText({ method: 'percent', value: '20', planned: '2', sampled: '3', defective: '1',
    report: 'QC3' })).toBe('比例抽检 20% · 应检 2 · 实检 3 · 不合格 1 · QC3');
});
