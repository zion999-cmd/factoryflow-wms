import { expect, it } from 'vitest';
import { releaseBody } from './protectionFacts';

it('部分解冻保留服务端原始剩余值与实物键，不用浮点重算', () => {
  const hold = { hold_id: 41, location_id: 9, identity_id: 71, remaining: '123456789012345.6789' };
  expect(releaseBody(hold, '0.1234')).toEqual({ action: 'release', hold_id: 41, qty: '0.1234',
    expected: { location_id: 9, identity_id: 71, remaining: '123456789012345.6789' } });
});
