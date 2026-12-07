/**
 * Exact decimal handling for quantities and money.
 *
 * The backend sends quantities as strings ("12.5000") because they are exact decimals. A
 * browser that runs them through `Number` loses that: 0.1 + 0.2 is not 0.3, and a stock
 * figure that drifts by a rounding error is a false business fact. So this module keeps
 * the string as the value and only formats it for display.
 */
export type Dec = string;

const DECIMAL = /^-?\d+(\.\d+)?$/;

export function isDec(value: unknown): value is Dec {
  return typeof value === 'string' && DECIMAL.test(value.trim());
}

/** Parse a decimal into scaled integers so addition never rounds. */
function parts(value: Dec): { sign: 1 | -1; int: string; frac: string } {
  const text = value.trim();
  const negative = text.startsWith('-');
  const body = negative ? text.slice(1) : text;
  const [int = '0', frac = ''] = body.split('.');
  return { sign: negative ? -1 : 1, int, frac };
}

/** Add two decimals exactly (display-level aggregation only, never business logic). */
export function addDec(a: Dec, b: Dec): Dec {
  const scale = Math.max(parts(a).frac.length, parts(b).frac.length);
  const scaled = (value: Dec) => {
    const { sign, int, frac } = parts(value);
    const digits = BigInt(`${int}${frac.padEnd(scale, '0') || '0'}` || '0');
    return sign === -1 ? -digits : digits;
  };
  const total = scaled(a) + scaled(b);
  const negative = total < 0n;
  const text = (negative ? -total : total).toString().padStart(scale + 1, '0');
  const cut = text.length - scale;
  const int = text.slice(0, cut);
  const frac = scale > 0 ? `.${text.slice(cut)}` : '';
  return `${negative ? '-' : ''}${int}${frac}`;
}

/** Render a decimal without trailing zeros, keeping the value exact. */
export function formatDec(value: Dec | null | undefined, fallback = '—'): string {
  if (value === null || value === undefined) return fallback;
  if (!isDec(value)) return String(value);
  const { sign, int, frac } = parts(value);
  const trimmed = frac.replace(/0+$/, '');
  const body = trimmed ? `${int}.${trimmed}` : int;
  return `${sign === -1 ? '-' : ''}${body}`;
}

/** True when the decimal is exactly zero (no parsing, no epsilon). */
export function isZero(value: Dec): boolean {
  if (!isDec(value)) return false;
  const { int, frac } = parts(value);
  return /^0*$/.test(int) && /^0*$/.test(frac);
}
