/**
 * Object pickers that read the server (P0006.3 §4.2).
 *
 * A business object is chosen from a **bounded, scope-correct, server-side search** - never typed
 * as a database id, never taken from a preloaded list of everything. The picker also surfaces the
 * facts that make a choice illegal (disabled, wrong owner, blocked lot) so the operator learns why
 * a candidate is missing rather than guessing.
 */
import { Select, Spin, Tag, Typography } from 'antd';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useSession } from '../../app/session-context';
import { describeError } from '../../api/errors';
import { loadPicker, type PickerKind, type PickerRow } from '../../api/console';

export interface ObjectPickerProps {
  kind: PickerKind;
  value?: number | null;
  onChange?: (value: number | null, row: PickerRow | null) => void;
  placeholder?: string;
  /** 来自已授权单据详情，搜索页外的当前值仍显示业务编码。 */
  currentObject?: { id: number; code: string };
  disabled?: boolean;
  /** restrict to a warehouse / owner chosen by the page (never widens the server scope) */
  warehouseId?: number | null;
  ownerId?: number | null;
  allowClear?: boolean;
  style?: React.CSSProperties;
  size?: 'small' | 'middle' | 'large';
  /** stable DOM id, for tests and for label association */
  id?: string;
}

function label(row: PickerRow): string {
  switch (row.kind ?? undefined) {
    default:
      return row.label && row.label !== row.code ? `${row.code} · ${row.label}` : row.code;
  }
}

export function ObjectPicker({
  kind, value, onChange, placeholder = '搜索并选择', disabled, warehouseId, ownerId,
  allowClear = true, style, size, id, currentObject,
}: ObjectPickerProps) {
  const { token } = useSession();
  const [rows, setRows] = useState<PickerRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const sequence = useRef(0);

  // The selected row is kept so the closed select can still show a label after the option list
  // is replaced by a new search.
  const [selected, setSelected] = useState<PickerRow | null>(null);

  useEffect(() => {
    if (value === null || value === undefined) setSelected(null);
  }, [value]);

  useEffect(() => {
    if (!token) return;
    const current = ++sequence.current;
    setLoading(true);
    setError(null);
    const timer = setTimeout(() => {
      void loadPicker(token, kind, { search, warehouseId, ownerId, limit: 30 })
        .then((next) => {
          if (current !== sequence.current) return;
          setRows(next);
          setSelected((current2) => current2 ?? next.find((row) => row.id === value) ?? null);
        })
        .catch((cause) => {
          if (current !== sequence.current) return;
          setError(describeError(cause));
          setRows([]);
        })
        .finally(() => {
          if (current === sequence.current) setLoading(false);
        });
    }, 200);
    return () => clearTimeout(timer);
  }, [token, kind, search, warehouseId, ownerId, value]);

  const options = useMemo(() => {
    const merged = [...rows];
    if (selected && !merged.some((row) => row.id === selected.id)) merged.unshift(selected);
    return merged.map((row) => ({
      value: row.id,
      label: label(row),
      row,
    }));
  }, [rows, selected]);

  return (
    <>
      <Select
        id={id}
        labelRender={currentObject ? ({ label, value }) =>
          label ?? (currentObject.id === value ? currentObject.code : '正在核对所选对象') : undefined}
        showSearch
        allowClear={allowClear}
        disabled={disabled}
        size={size}
        style={{ minWidth: 220, ...style }}
        placeholder={placeholder}
        value={value ?? undefined}
        filterOption={false}
        onSearch={setSearch}
        notFoundContent={loading ? <Spin size="small" /> : '无匹配'}
        options={options.map((option) => ({ value: option.value, label: option.label }))}
        onChange={(next) => {
          const row = options.find((option) => option.value === next)?.row ?? null;
          setSelected(row);
          onChange?.(next ?? null, row);
        }}
        onClear={() => {
          setSelected(null);
          onChange?.(null, null);
        }}
      />
      {error && (
        <Typography.Text type="danger" style={{ fontSize: 12 }}>
          候选查询失败：{error}
        </Typography.Text>
      )}
    </>
  );
}

/** A read-only reference to an object, shown beside a document header. */
export function ObjectRef({ label: text, value }: { label: string; value?: string | number | null }) {
  return (
    <span style={{ marginRight: 16, fontSize: 13 }}>
      <Typography.Text type="secondary">{text}</Typography.Text>{' '}
      {value === null || value === undefined || value === '' ? (
        <Tag>—</Tag>
      ) : (
        <Typography.Text strong>{value}</Typography.Text>
      )}
    </span>
  );
}
