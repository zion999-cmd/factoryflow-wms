import { describe, expect, it } from 'vitest';
import { addDec, formatDec, isDec, isZero } from './decimal';

describe('decimal handling', () => {
  it('keeps quantity strings exact instead of parsing to float', () => {
    expect(addDec('0.1', '0.2')).toBe('0.3');
    expect(addDec('1000.0001', '0.0009')).toBe('1000.0010');
    expect(addDec('-2.5', '2.5')).toBe('0.0');
  });

  it('renders without inventing precision', () => {
    expect(formatDec('12.5000')).toBe('12.5');
    expect(formatDec('0.0000')).toBe('0');
    expect(formatDec(null)).toBe('—');
    expect(formatDec('invalid')).toBe('invalid');
  });

  it('recognises exact zero and rejects non-decimals', () => {
    expect(isZero('0.0000')).toBe(true);
    expect(isZero('0.0001')).toBe(false);
    expect(isDec('12.5')).toBe(true);
    expect(isDec('1e5')).toBe(false);
  });
});
