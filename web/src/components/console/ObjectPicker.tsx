/**
 * Object pickers that read the server (P0006.3 §4.2).
 *
 * A business object is chosen from a **bounded, scope-correct, server-side search** - never typed
 * as a database id, never taken from a preloaded list of everything. The picker also surfaces the
 * facts that make a choice illegal (disabled, wrong owner, blocked lot) so the operator learns why
 * a candidate is missing rather than guessing.
 */
import { Select, Spin, Tag, Typography } from 'antd';
import { useEffect, useMemo, useState } from 'react';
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

  const [selected, setSelected] = useState<PickerRow | null>(null);
  const [offset, setOffset] = useState(0);
  const [more, setMore] = useState(false);
  const [selectionError, setSelectionError] = useState<string | null>(null);

  useEffect(() => {
    setRows([]);
    setMore(false);
    setOffset(0);
  }, [token, kind, search, warehouseId, ownerId]);

  useEffect(() => {
    let live = true;
    setSelectionError(null);
    setSelected(null);
    if (!token || value == null) return;
    void loadPicker(token, kind, { warehouseId, ownerId, objectId: value, limit: 1 })
      .then((result) => {
        if (!live) return;
        const row = result.find((item) => item.id === value);
        if (row) setSelected(row);
        else setSelectionError('原选择已不可用，请重新选择。');
      })
      .catch((cause) => { if (live) setSelectionError(describeError(cause)); });
    return () => { live = false; };
  }, [token, kind, value, warehouseId, ownerId]);

  useEffect(() => {
    if (!token) return;
    let live = true;
    setLoading(true);
    setError(null);
    const timer = setTimeout(() => {
      void loadPicker(token, kind, { search, warehouseId, ownerId, offset, limit: 31 })
        .then((next) => {
          if (!live) return;
          setMore(next.length > 30);
          setRows((prev) => {
            const all = offset ? [...prev, ...next.slice(0, 30)] : next.slice(0, 30);
            return [...new Map(all.map((row) => [row.id, row])).values()];
          });
        })
        .catch((cause) => {
          if (!live) return;
          setError(describeError(cause));
          setMore(false);
        })
        .finally(() => {
          if (live) setLoading(false);
        });
    }, 200);
    return () => { live = false; clearTimeout(timer); };
  }, [token, kind, search, warehouseId, ownerId, offset]);

  const options = useMemo(() => {
    const merged = [...rows];
    if (!search && selected && selected.id === value && !merged.some((row) => row.id === selected.id)) merged.unshift(selected);
    return merged.map((row) => ({
      value: row.id,
      label: label(row),
      row,
    }));
  }, [rows, selected, search, value]);

  return (
    <>
      <Select
        id={id}
        labelRender={({ label: text, value: idValue }) =>
          text ?? (selected && selected.id === idValue ? label(selected)
            : currentObject && currentObject.id === idValue && !selectionError
              ? currentObject.code : selectionError ? '请重新选择' : '正在核对所选对象')}
        onPopupScroll={(event) => {
          const list = event.currentTarget;
          if (more && !loading && list.scrollTop + list.clientHeight >= list.scrollHeight - 32) {
            setMore(false);
            setOffset(offset + 30);
          }
        }}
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
      {selectionError && <Typography.Text type="danger">{selectionError}</Typography.Text>}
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
