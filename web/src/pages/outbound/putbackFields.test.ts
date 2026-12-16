import { expect, test } from 'vitest';
import { confirmations } from './putbackFields';

test('退拣分别收集货位、实数与受控身份', () => {
  expect(confirmations({ hu_code: null, serial_no: null }).map(([key]) => key)).toEqual(['to_code', 'qty']);
  expect(confirmations({ hu_code: 'H', serial_no: 'S' }).map(([key]) => key))
    .toEqual(['to_code', 'qty', 'hu_code', 'serial_no']);
});
