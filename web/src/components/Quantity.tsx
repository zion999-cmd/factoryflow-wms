import { Typography } from 'antd';
import { formatDec, type Dec } from '../api/decimal';

/** Quantity/money rendering: exact string in, exact string out, unit beside the number. */
export function Quantity({ value, uom }: { value?: Dec | null; uom?: string | null }) {
  if (value === null || value === undefined) return <Typography.Text type="secondary">—</Typography.Text>;
  return (
    <span style={{ fontVariantNumeric: 'tabular-nums' }}>
      {formatDec(value)}
      {uom ? <Typography.Text type="secondary"> {uom}</Typography.Text> : null}
    </span>
  );
}
