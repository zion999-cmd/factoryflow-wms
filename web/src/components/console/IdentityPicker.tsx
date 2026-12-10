/**
 * Stock identity picker (P0006.3 §4.2 / §6).
 *
 * Stock operations name an **inventory identity** (product + owner + lot/serial + quality + HU),
 * and typing its database id is not an interaction. This picker searches real stock rows through
 * the console read (`CAP-WEB-003`) and shows the facts that make a choice legal: location, owner,
 * quality, quantity and whether it is allocatable.
 *
 * The selected row is the *authorised* stock the caller can already see - which is exactly the set
 * the write will re-authorise.
 */
import { Select, Spin, Tag, Typography } from 'antd';
import { useEffect, useRef, useState } from 'react';
import { useSession } from '../../app/session-context';
import { describeError } from '../../api/errors';
import { loadStock, type StockRow } from '../../api/console';

export interface IdentityPickerProps {
  value?: number | null;
  onChange?: (identityId: number | null, row: StockRow | null) => void;
  warehouseId?: number | null;
  ownerId?: number | null;
  productId?: number | null;
  /** only show stock that can actually be allocated */
  allocatableOnly?: boolean;
  qualityStatus?: string[];
  /** restrict the offer to what one container actually holds */
  huCode?: string;
  placeholder?: string;
  disabled?: boolean;
  style?: React.CSSProperties;
}

function label(row: StockRow): string {
  return `${row.sku ?? row.product_id} @ ${row.location_code ?? '?'} · ${
    row.on_hand} ${row.uom}${row.lot_code ? ` · 批次 ${row.lot_code}` : ''}${
    row.hu_code ? ` · ${row.hu_code}` : ''} · ${row.quality_status ?? ''}`;
}

export function IdentityPicker({
  value, onChange, warehouseId, ownerId, productId, allocatableOnly, qualityStatus, huCode,
  placeholder = '搜索库存身份', disabled, style,
}: IdentityPickerProps) {
  const { token } = useSession();
  const [rows, setRows] = useState<StockRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<StockRow | null>(null);
  const [search, setSearch] = useState('');
  const sequence = useRef(0);
  const qualityKey = (qualityStatus ?? []).join(',');

  useEffect(() => {
    if (!token) return;
    const current = ++sequence.current;
    setLoading(true);
    const timer = window.setTimeout(() => {
      void loadStock(token, {
        warehouse_id: warehouseId ?? undefined,
        owner_id: ownerId ?? undefined,
        product_id: productId ?? undefined,
        // inside a container panel only what the container actually holds may be chosen
        hu_code: huCode || undefined,
        quality_status: qualityStatus,
        limit: 40,
      }).then((page) => {
        if (current !== sequence.current) return;
        setRows(page.rows);
        setSelected((existing) => existing ?? page.rows.find((row) => row.identity_id === value)
          ?? null);
      }).catch((cause) => {
        if (current !== sequence.current) return;
        setError(describeError(cause));
      }).finally(() => {
        if (current === sequence.current) setLoading(false);
      });
    }, 200);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token, warehouseId, ownerId, productId, qualityKey, value]);

  const options = [...rows];
  if (selected && !options.some((row) => row.identity_id === selected.identity_id)) {
    options.unshift(selected);
  }
  const filtered = search
    ? options.filter((row) => label(row).toLowerCase().includes(search.toLowerCase()))
    : options;

  return (
    <>
      <Select
        showSearch
        allowClear
        disabled={disabled}
        style={{ minWidth: 320, ...style }}
        placeholder={placeholder}
        value={value ?? undefined}
        filterOption={false}
        onSearch={setSearch}
        notFoundContent={loading ? <Spin size="small" /> : '没有可用的库存'}
        options={(allocatableOnly ? filtered.filter((row) => Number(row.allocatable) > 0)
          : filtered).map((row) => ({ value: row.identity_id, label: label(row) }))}
        onChange={(next) => {
          const row = options.find((item) => item.identity_id === next) ?? null;
          setSelected(row);
          onChange?.(next ?? null, row);
        }}
      />
      {selected && (
        <Typography.Text type="secondary" style={{ fontSize: 12, marginLeft: 8 }}>
          <Tag>身份 {selected.identity_id}</Tag>
          在手 {selected.on_hand} {selected.uom} · 可分配 {selected.allocatable}
        </Typography.Text>
      )}
      {error && (
        <Typography.Text type="danger" style={{ fontSize: 12 }}>库存查询失败：{error}</Typography.Text>
      )}
    </>
  );
}
