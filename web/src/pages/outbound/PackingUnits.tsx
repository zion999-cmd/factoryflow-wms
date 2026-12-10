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
import { useSubmission } from '../../api/submission';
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
  contents?: { identity_id: number; qty: string; uom?: string }[];
  bindings?: { line_no: number; qty: string }[];
}

const ACTION_LABEL: Record<string, string> = {
  open: '开箱', seal: '封箱', reopen: '重新打开', unpack: '拆包',
  repack: '换装（重新包装）', link_shipment: '绑定发运单', cancel: '取消包装单元',
};

export function PackingUnits({ order, onChanged }: {
  order: OutboundOrderRow; onChanged: () => void;
}) {
  const { write } = useSubmission();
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

  // Staged, not-yet-shipped bindings are the only legal content of a packing unit.
  const stagedBindings = order.lines.flatMap((line) => (line.staged ?? [])
    .filter((item) => item.state !== 'shipped' && Number(item.qty) > 0)
    .map((item) => ({ ...item, line_no: line.line_no, uom: line.uom })));

  const run = async (action: string, extra: Record<string, unknown> = {}) => {
    const outcome = await write('CAP-OUT-012',
      { action, ...(lookup ? { code: lookup } : {}), ...extra });
    if (outcome.kind === 'done') {
      onChanged();
      if (lookup) void describe.reload();
    }
  };

  return (
    <Card size="small" title="包装单元（发运容器，不改变库存数量）" style={{ marginTop: 12 }}>
      <Descriptions size="small" column={2} style={{ marginBottom: 8 }} items={[
        { key: 'order', label: '出库单', children: order.order_no },
        { key: 'staged', label: '可包装暂存绑定', children: stagedBindings.length },
      ]} />
      <Space wrap style={{ marginBottom: 8 }}>
        <Input size="small" placeholder="包装单元编码" style={{ width: 180 }}
          value={code} onChange={(event) => setCode(event.target.value)} />
        <Button size="small" onClick={() => setLookup(code || null)}>查询内容</Button>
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
          onDone={async () => {
            setLookup(code || null);
            onChanged();
          }}
        />
      </Space>

      {describe.error && <Alert type="warning" showIcon message={describe.error} />}
      {unit?.code && (
        <Space direction="vertical" style={{ width: '100%' }} size={8}>
          <Space wrap>
            <Tag color="blue">{unit.code}</Tag>
            <StatusTag state={unit.state} />
            <Typography.Text type="secondary">
              HU {unit.hu_id ?? '—'} · 发运单 {unit.shipment_id ?? '未绑定'}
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
            locale={{ emptyText: '包装单元内容由封箱时的暂存绑定决定' }}
            columns={[
              { title: '库存身份', dataIndex: 'identity_id', width: 110 },
              { title: '数量', dataIndex: 'qty', width: 100 },
              { title: '单位', dataIndex: 'uom', width: 80,
                render: (value: string | undefined) => value ?? '—' },
            ]}
          />

          <Space wrap>
            {unit.state === 'open' && stagedBindings.length > 0 && (
              // 装箱是真实动作：把已拣到暂存的货装进这个容器，否则箱子是空的、封不了。
              // 走统一的提交表单，这样 command_ref 与"结果未知"处理和其它写操作一致。
              <OperationForm
                capabilityId="CAP-WEB-016"
                title={`装箱（${unit.code}）`}
                buttonLabel={`装箱（装入 ${stagedBindings.length} 个暂存绑定）`}
                buttonProps={{ size: 'small' }}
                base={{ action: 'load' }}
                description="装箱把暂存绑定装进包装单元的容器：移动库位，不改变数量。"
                fields={[
                  { name: 'hu_id', label: '包装容器', initialValue: unit.hu_id ?? undefined,
                    render: () => <ObjectPicker kind="hu" disabled /> },
                  // 已拣到暂存的货仍被本单预占：装箱要显式确认"把预占一起搬进箱子"，
                  // 并留下原因——静默搬动预占会让对账无从解释。
                  { name: 'allow_held', label: '含预占库存', initialValue: 'yes',
                    help: '暂存绑定通常仍被本单预占；不确认就无法装进容器。',
                    render: () => <Select defaultValue="yes"
                      options={[{ value: 'no', label: '否（有预占就拒绝）' },
                        { value: 'yes', label: '是，连同预占一起装入' }]} /> },
                  { name: 'reason', label: '原因', initialValue: '包装发货',
                    rules: [{ required: true, message: '需要原因' }] },
                ]}
                payload={(values) => {
                  const binding = stagedBindings[0];
                  if (!binding) return { action: 'load' };
                  return { action: 'load', hu_id: Number(values.hu_id),
                    location_id: binding.staging_location_id,
                    identity_id: binding.identity_id, qty: String(binding.qty),
                    allow_held: values.allow_held === 'yes',
                    reason: String(values.reason ?? '') };
                }}
                onDone={() => { void describe.reload(); onChanged(); }}
              />
            )}
            {unit.state === 'open' && (
              <Button size="small" type="primary" onClick={() => void run('seal')}>封箱</Button>
            )}
            {unit.state === 'sealed' && (
              <Button size="small" onClick={() => void run('reopen')}>重新打开</Button>
            )}
            {unit.state === 'sealed' && (
              <OperationForm
                capabilityId="CAP-OUT-012"
                title={`绑定发运单（${unit.code}）`}
                buttonLabel="绑定发运单"
                buttonProps={{ size: 'small' }}
                base={{ action: 'link_shipment' }}
                description="装箱与发运是两件事：绑定只说明这个箱子随哪一票发运。"
                fields={[
                  // the shipments of this very order: an operator picks one, never types an id
                  { name: 'shipment_id', label: '发运单',
                    rules: [{ required: true, message: '需要发运单' }],
                    render: () => <Select placeholder="选择本单的发运单"
                      options={(order.shipments ?? []).map((row) => ({
                        value: row.id,
                        label: `${row.shipment_no} · ${row.state}`,
                      }))} /> },
                ]}
                payload={(values) => ({ action: 'link_shipment',
                  code: unit.code, shipment_id: Number(values.shipment_id) })}
                onDone={() => void describe.reload()}
              />
            )}
            {unit.state !== 'cancelled' && (
              <Button size="small" danger onClick={() => void run('unpack')}>拆包</Button>
            )}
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
              onDone={() => void describe.reload()}
            />
            {unit.state !== 'cancelled' && (
              <Button size="small" onClick={() => void run('cancel')}>取消单元</Button>
            )}
          </Space>
        </Space>
      )}

      {stagedBindings.length === 0 && (
        <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
          暂存为空：拣货过账后才有可包装的绑定。包装不产生库存，只有发运过账才减少在手数量。
        </Typography.Paragraph>
      )}
    </Card>
  );
}

export { ACTION_LABEL };
