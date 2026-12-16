import { Alert, Button, Input, InputNumber, Space, Table } from 'antd';
import type { PutbackLine } from '../../api/console';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { OperationForm } from '../../components/console/OperationForm';
import { Quantity } from '../../components/Quantity';
import { confirmations } from './putbackFields';

export function ReturnedItems({ items }: { items: PutbackLine[] }) {
  return <Table size="small" pagination={false} rowKey="step" dataSource={items} scroll={{ x: 'max-content' }}
    columns={[
      { title: '项次', dataIndex: 'step' }, { title: '订单行', dataIndex: 'line_no' },
      { title: '物料', dataIndex: 'sku' },
      { title: '批次 / 序列 / 载具', render: (_, row) => [row.lot_code, row.serial_no, row.hu_code].filter(Boolean).join(' / ') || '—' },
      { title: '退回数量', render: (_, row) => <Quantity value={row.qty} uom={row.uom} /> },
      { title: '暂存位', dataIndex: 'from_code' }, { title: '原货位', dataIndex: 'to_code' },
    ]} />;
}

export function Putback({ orderId, done }: { orderId: number; done: () => void }) {
  const { data, loading, error, reload } = useCapabilityRead<{
    digest: string; order_no: string; returns: PutbackLine[];
  }>('CAP-OUT-020', { order_id: orderId });
  return <Space direction="vertical" style={{ width: '100%' }}>
    <Alert type={error ? 'error' : 'warning'} showIcon message={error ||
      '退回原位后仍由本单预占。需要终止余量时另行办理。请按清单逐项核对实物。'}
      action={<Button size="small" onClick={reload} loading={loading}>重新核对</Button>} />
    {data && !loading && !error && <>
      <ReturnedItems items={data.returns} />
      <OperationForm key={data.digest} capabilityId="CAP-OUT-021" buttonLabel="确认实际退回"
        title={'退拣回原位 ' + data.order_no}
        description="确认现场已经回位，按货位和实数一次提交全部退拣项。"
        base={{ order_id: orderId, digest: data.digest }}
        fields={[...data.returns.flatMap(item => confirmations(item).map(([key, name]) => ({
          name: item.step + '-' + key, label: '第 ' + item.step + ' 项' + name,
          rules: [{ required: true, message: '请填写' + name }],
          help: key === 'qty' ? item.sku + ' · ' + item.uom : undefined,
          render: () => key === 'qty' ? <InputNumber stringMode min="0.0001" placeholder="实际退回数量" />
            : <Input maxLength={200} placeholder={'扫描' + name} />,
        }))), { name: 'reason', label: '退拣依据', rules: [{ required: true, message: '请输入依据' }] }]}
        payload={values => ({ reason: values.reason, observed: data.returns.map(item => ({
          step: item.step, ...Object.fromEntries(confirmations(item).map(([key]) =>
            [key, String(values[item.step + '-' + key]).trim()])),
        })) })} onDone={done} />
    </>}
  </Space>;
}
