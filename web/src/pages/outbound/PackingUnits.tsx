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
import { Alert, Button, Card, Descriptions, Input, Space, Table, Tag, Typography } from 'antd';
import { useState } from 'react';
import { StatusTag } from '../../components/StatusTag';
import { OperationForm } from '../../components/console/OperationForm';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { useSubmission } from '../../api/submission';
import type { OutboundOrderRow } from '../../api/console';

interface PackingUnitView {
  id?: number;
  code: string;
  state?: string;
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
  );
  const unit = describe.data;

  // Staged, not-yet-shipped bindings are the only legal content of a packing unit.
  const stagedBindings = order.lines.flatMap((line) => (line.staged ?? [])
    .filter((item) => item.state !== 'shipped' && Number(item.qty) > 0)
    .map((item) => ({ ...item, line_no: line.line_no, uom: line.uom })));

  const run = async (action: string, extra: Record<string, unknown> = {}) => {
    const outcome = await write('CAP-OUT-012',
      { action, order_id: order.id, ...(lookup ? { code: lookup } : {}), ...extra });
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
          base={{ action: 'open', order_id: order.id }}
          description="开箱创建一个包装单元；它不会扣减库存，也不代表已装箱。"
          fields={[
            { name: 'code', label: '包装单元编码',
              rules: [{ required: true, message: '需要编码' }] },
            { name: 'note', label: '备注（可选）' },
          ]}
          payload={(values) => ({ action: 'open', order_id: order.id,
            code: values.code, note: values.note || undefined })}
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
                base={{ action: 'link_shipment', order_id: order.id }}
                description="装箱与发运是两件事：绑定只说明这个箱子随哪一票发运。"
                fields={[
                  { name: 'shipment_id', label: '发运单编号',
                    rules: [{ required: true, message: '需要发运单' }] },
                ]}
                payload={(values) => ({ action: 'link_shipment', order_id: order.id,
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
              base={{ action: 'create_repack_task', order_id: order.id }}
              description="换装是仓库任务：先建任务、现场确认，再执行；包装单元本身不是库存身份。"
              fields={[
                { name: 'to_code', label: '目标包装单元编码',
                  rules: [{ required: true, message: '需要目标编码' }] },
                { name: 'reason', label: '原因', rules: [{ required: true, message: '需要原因' }] },
              ]}
              payload={(values) => ({ action: 'create_repack_task', order_id: order.id,
                code: unit.code, to_code: values.to_code, reason: values.reason })}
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
