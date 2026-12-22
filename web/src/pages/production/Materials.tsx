import { Button, Input, Space } from 'antd';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import type { Material } from './facts';

export function Materials({ value, onChange, owner, single, safety }: {
  single?: boolean; safety?: boolean; value?: Material[]; onChange?: (items: Material[]) => void; owner?: number | null;
}) {
  const rows = value ?? [{ qty: '' }];
  const patch = (index: number, fields: Partial<Material>) => {
    onChange?.(rows.map((row, i) => i === index ? { ...row, ...fields } : row));
  };
  return <Space direction="vertical">
    {rows.map((row, index) => <Space wrap key={index}>
      <ObjectPicker kind="product" disabled={!owner} ownerId={owner} value={row.product_id}
        placeholder="检索物料" style={{ width: 240 }} onChange={(id, p) =>
          patch(index, { product_id: id ?? undefined, uom: p?.uom, sku: p?.code })} />
      <Input value={row.qty} placeholder="需求数量" style={{ width: 155 }} addonAfter={row.uom || '单位'}
        onChange={e => patch(index, { qty: e.target.value })} />
      {safety && <Input style={{ width: 175 }} placeholder="情景安全线（可选）" value={row.safety ?? ''}
        onChange={e => patch(index, { safety: e.target.value })} />}
      {!single && <Button disabled={rows.length === 1} onClick={() => onChange?.(rows.filter((_, i) => i !== index))}>移除</Button>}
    </Space>)}
    {!single && <Button disabled={rows.length >= 100} onClick={() => onChange?.([...rows, { qty: '' }])}>增加物料</Button>}
  </Space>;
}
