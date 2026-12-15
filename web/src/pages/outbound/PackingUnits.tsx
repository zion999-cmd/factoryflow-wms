/**
 * Packing units (P0006.3 §7.4).
 *
 * A packing unit is a *shipping* container, not a stock identity: opening, sealing, unpacking and
 * repacking never change on-hand quantity - they describe what the customer receives and what the
 * shipment binds. The panel keeps that distinction visible (stock vs unit vs HU) and only offers the
 * transitions the lifecycle allows.
 *
 * `CAP-OUT-012` implements the lifecycle; the repack flow is a real warehouse task
 * (`create_repack_task` → confirm → cancel), so it is shown as one.
 */
import { Alert, Button, Card, Descriptions, Input, Select, Space, Table, Tag,
  Typography } from 'antd';
import { useState } from 'react';
import { StatusTag } from '../../components/StatusTag';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { OperationForm } from '../../components/console/OperationForm';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import type { OutboundOrderRow } from '../../api/console';

interface PackingUnitView {
  id?: number;
  code: string;
  state?: string;
  /** `describe` answers the container as an object, not as a bare id */
  hu?: { id: number; code: string; hu_type?: string; location_id?: number | null } | null;
  shipment?: { id: number; shipment_no: string; state: string } | null;
  hu_id?: number | null;
  shipment_id?: number | null;
  sealed_at?: string | null;
  sealed_by?: string | null;
  repack_of_id?: number | null;
  contents?: { identity_id: number; sku?: string; qty: string; uom?: string }[];
  bindings?: { line_no: number; qty: string }[];
}

const ACTION_LABEL: Record<string, string> = {
  open: '开箱', seal: '封箱', reopen: '重新打开', unpack: '拆包',
  repack: '换装（重新包装）', link_shipment: '绑定发运单', cancel: '取消包装单元',
};

export function PackingUnits({ order, onChanged }: {
  order: OutboundOrderRow; onChanged: () => void;
}) {
  const [code, setCode] = useState('');
  const [lookup, setLookup] = useState<string | null>(null);
  const describe = useCapabilityRead<PackingUnitView>(
    'CAP-OUT-012', lookup ? { action: 'describe', code: lookup } : null,
    // `describe` answers `{action, unit}`；the unit carries its container and shipment as objects
    (result) => {
      const raw = (result as { unit?: PackingUnitView }).unit ?? (result as PackingUnitView);
      return { ...raw, hu_id: raw.hu?.id ?? raw.hu_id ?? null,
        shipment_id: raw.shipment?.id ?? raw.shipment_id ?? null };
    },
  );
  const unit = describe.data;

  const active = order.lines.flatMap(line => (line.staged ?? [])
    .filter(row => ['bound', 'partially_shipped'].includes(row.state) && Number(row.qty) > 0)
    .map(row => ({ ...row, sku: line.sku, line_no: line.line_no, uom: line.uom })));
  const stagedBindings = active.filter(row => !row.hu_id && !row.packing_unit_id && !row.draft_no);
  const inside = active.filter(row => row.packing_unit_id === unit?.id);
  const refresh = () => { void describe.reload(); onChanged(); };
  const choose = (value: string) => {
    setCode(value);
    if (lookup === value) void describe.reload();
    else setLookup(value || null);
  };
  const packedCodes = [...new Set(active.map(row => row.packing_code).filter(Boolean))];
  const drafts = order.shipments.filter(row => row.state === 'draft' &&
    row.lines.some(line => line.hu_id === unit?.hu_id));

  return (
    <Card size="small" title="包装单元（发运容器，不改变库存数量）" style={{ marginTop: 12 }}>
      <Descriptions size="small" column={2} style={{ marginBottom: 8 }} items={[
        { key: 'order', label: '出库单', children: order.order_no },
        { key: 'staged', label: '可包装暂存绑定', children: stagedBindings.length },
      ]} />
      <Space wrap style={{ marginBottom: 8 }}>
        <Input size="small" placeholder="包装单元编码" style={{ width: 180 }}
          value={code} onChange={(event) => setCode(event.target.value)} />
        <Button size="small" onClick={() => choose(code.trim())}>查询内容</Button>
        {packedCodes.map(value => value && <Button key={value} size="small"
          onClick={() => choose(value)}>查看 {value}</Button>)}
        <OperationForm
          capabilityId="CAP-OUT-012"
          title={`开箱（出库单 ${order.order_no}）`}
          buttonLabel="开箱"
          buttonProps={{ size: 'small', type: 'primary' }}
          base={{ action: 'open' }}
          description="开箱创建一个包装单元；它不会扣减库存，也不代表已装箱。"
          fields={[
            { name: 'code', label: '包装单元编码',
              rules: [{ required: true, message: '需要编码' }] },
            // 包装单元是容器的一个身份：它必须绑定一个真实 HU（容器），而不是凭空存在
            { name: 'hu_id', label: '发运容器',
              rules: [{ required: true, message: '选择容器' }],
              render: () => <ObjectPicker kind="hu" /> },
            { name: 'reason', label: '备注（可选）' },
          ]}
          payload={(values) => ({ action: 'open', code: values.code,
            hu_id: Number(values.hu_id), reason: values.reason || undefined })}
          onDone={result => {
            choose((result as { unit: PackingUnitView }).unit.code);
            onChanged();
          }}
        />
      </Space>

      {describe.error && <Alert type="warning" showIcon message={describe.error} />}
      {unit?.code && unit.code === lookup && (
        <Space direction="vertical" style={{ width: '100%' }} size={8}>
          <Space wrap>
            <Tag color="blue">{unit.code}</Tag>
            <StatusTag state={unit.state} />
            <Typography.Text type="secondary">
              容器 {unit.hu?.code ?? '—'} · 发运单 {unit.shipment?.shipment_no ?? '未绑定'}
            </Typography.Text>
            {unit.sealed_at && (
              <Typography.Text type="secondary">
                封箱 {unit.sealed_at.replace('T', ' ').slice(0, 19)}（{unit.sealed_by}）
              </Typography.Text>
            )}
            {unit.repack_of_id && (
              <Typography.Text type="secondary">换装自 #{unit.repack_of_id}</Typography.Text>
            )}
          </Space>

          <Table
            size="small"
            rowKey={(row) => `${row.identity_id}`}
            pagination={false}
            dataSource={unit.contents ?? []}
            locale={{ emptyText: '箱内暂无实物' }}
            columns={[
              { title: '物料编码', dataIndex: 'sku', width: 110 },
              { title: '数量', dataIndex: 'qty', width: 100 },
              { title: '单位', dataIndex: 'uom', width: 80,
                render: (value: string | undefined) => value ?? '—' },
            ]}
          />

          <Space wrap>
            {unit.state === 'open' && stagedBindings.length > 0 && (
              <OperationForm
                key={unit.code}
                capabilityId="CAP-OUT-012"
                title={`装箱（${unit.code}）`}
                buttonLabel="核对并装箱"
                buttonProps={{ size: 'small', type: 'primary' }}
                base={{ action: 'pack_staged', order_id: order.id, code: unit.code }}
                description={`核对暂存位 ${order.staging_code ?? '待核实'}、物料及容器 ${unit.hu?.code}。按实装数量转移本单预占。`}
                fields={[
                  { name: 'binding_id', label: '暂存货物',
                    initialValue: stagedBindings.length === 1 ? stagedBindings[0]?.id : undefined,
                    rules: [{ required: true, message: '请选择实际装入的货物' }],
                    render: () => <Select options={stagedBindings.map((row, index) => ({
                      value: row.id, label: `第 ${row.line_no} 行 · ${row.sku} · ${row.lot_code ?? '无批次'} ${row.serial_no ?? ''} · ${row.qty} ${row.uom} · 第 ${index + 1} 份`,
                    }))} /> },
                  { name: 'qty', label: '实装数量', rules: [{ required: true, message: '请填写实际数量' }] },
                ]}
                payload={values => ({ binding_id: Number(values.binding_id), qty: String(values.qty) })}
                onDone={refresh}
              />
            )}
            {unit.state === 'open' && inside.filter(row => !row.draft_no).map((row, index) => (
              <OperationForm key={row.id} capabilityId="CAP-OUT-012"
                title={`撤装 ${unit.code} · ${row.sku}`}
                buttonLabel={`撤装第 ${index + 1} 份 · ${row.sku} × ${row.qty} ${row.uom}`}
                buttonProps={{ size: 'small' }}
                base={{ action: 'unpack_staged', order_id: order.id, code: unit.code,
                  binding_id: row.id, qty: row.qty }}
                description="请确认本份实物已完整移回暂存散件。原订单继续预占该数量。"
                fields={[]} onDone={refresh} />
            ))}
            {unit.state === 'open' && !!unit.contents?.length && (
              <OperationForm capabilityId="CAP-OUT-012" title={`封箱 ${unit.code}`}
                buttonLabel="封箱" buttonProps={{ size: 'small', type: 'primary' }}
                base={{ action: 'seal', code: unit.code }} description="请核实箱内物料、批次和数量后封箱。"
                fields={[]} onDone={refresh} />
            )}
            {unit.state === 'sealed' && (
              <OperationForm capabilityId="CAP-OUT-012" title={`重新打开 ${unit.code}`}
                buttonLabel="重新打开" buttonProps={{ size: 'small' }}
                base={{ action: 'reopen', code: unit.code }}
                description="重开会解除本箱的发运关联，重新封箱后必须再次绑定。"
                fields={[{ name: 'reason', label: '原因', rules: [{ required: true }] }]} onDone={refresh} />
            )}
            {unit.state === 'sealed' && !unit.shipment && drafts.length > 0 && (
              <OperationForm capabilityId="CAP-OUT-012" title={`绑定发运单（${unit.code}）`}
                buttonLabel="绑定发运单" buttonProps={{ size: 'small' }}
                base={{ action: 'link_shipment', code: unit.code }}
                fields={[{ name: 'shipment_id', label: '发运单',
                  initialValue: drafts.length === 1 ? drafts[0]?.id : undefined,
                  rules: [{ required: true, message: '需要发运单' }],
                  render: () => <Select placeholder="选择本单的发运单" options={drafts.map(row => ({
                    value: row.id, label: row.shipment_no,
                  }))} /> }]}
                onDone={refresh} />
            )}
            {['open', 'sealed'].includes(unit.state ?? '') && !unit.shipment && !inside.length && !!unit.contents?.length && (
              <OperationForm capabilityId="CAP-OUT-012" title={`拆包 ${unit.code}`}
                buttonLabel="拆包" buttonProps={{ size: 'small' }}
                base={{ action: 'unpack', code: unit.code }}
                fields={[{ name: 'target_hu_id', label: '接收容器', rules: [{ required: true }],
                  render: () => <ObjectPicker kind="hu" /> }]} onDone={refresh} />
            )}
            {['open', 'sealed'].includes(unit.state ?? '') && !unit.shipment && !inside.length && !!unit.contents?.length && (
            <OperationForm
              capabilityId="CAP-OUT-012"
              title={`换装（${unit.code}）`}
              buttonLabel="换装（生成任务）"
              buttonProps={{ size: 'small' }}
              base={{ action: 'create_repack_task' }}
              description="换装是仓库任务：先建任务、现场确认，再执行；包装单元本身不是库存身份。"
              fields={[
                { name: 'to_code', label: '目标包装单元编码',
                  rules: [{ required: true, message: '需要目标编码' }] },
                { name: 'reason', label: '原因', rules: [{ required: true, message: '需要原因' }] },
              ]}
              payload={(values) => ({ action: 'create_repack_task',
                code: unit.code, new_code: values.to_code, reason: values.reason })}
              onDone={refresh}
            />)}
            {['open', 'sealed'].includes(unit.state ?? '') && !inside.length && !unit.shipment && (
              <OperationForm capabilityId="CAP-OUT-012" title={`取消单元 ${unit.code}`}
                buttonLabel="取消单元" buttonProps={{ size: 'small', danger: true }}
                base={{ action: 'cancel', code: unit.code }}
                fields={[{ name: 'reason', label: '原因', rules: [{ required: true }] }]} onDone={refresh} />
            )}
          </Space>
        </Space>
      )}

      {stagedBindings.length === 0 && (
        <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
          没有待装箱的散件。已装箱的货物请按箱核对并绑定发运单。
        </Typography.Paragraph>
      )}
    </Card>
  );
}

export { ACTION_LABEL };
