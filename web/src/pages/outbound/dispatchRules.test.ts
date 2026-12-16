import { expect, test } from 'vitest';
import { dispatchControls, scanFields } from './dispatchRules';

test('逐行复核时按实际身份收集所有维度', () => {
  expect(scanFields({}).map(([key]) => key)).toEqual(['sku', 'qty']);
  expect(scanFields({ packing_code: 'P', hu_code: 'H', lot_code: 'L', serial_no: 'S' }).map(([key]) => key))
    .toEqual(['sku', 'qty', 'packing_code', 'hu_code', 'lot_code', 'serial_no']);
});

test('发运、撤销和装卸入口随现场事实变化', () => {
  expect(dispatchControls('direct', [])).toEqual({ action: null, revision: 0, canShip: true, canCancel: true });
  expect(dispatchControls('checked', [])).toEqual({ action: 'verify', revision: 0, canShip: false, canCancel: true });
  const history = [{ revision: 1, action: 'verify' }] as Parameters<typeof dispatchControls>[1];
  expect(dispatchControls('checked', history)).toEqual({ action: 'load', revision: 1, canShip: false, canCancel: true });
  history.push({ revision: 2, action: 'load' });
  expect(dispatchControls('checked', history)).toEqual({ action: 'unload', revision: 2, canShip: true, canCancel: false });
  history.push({ revision: 3, action: 'unload' });
  expect(dispatchControls('checked', history)).toEqual({ action: 'verify', revision: 3, canShip: false, canCancel: true });
});
