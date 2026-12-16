import { Alert, Input, InputNumber, Space, Tag } from 'antd';
import type { OutboundOrderRow, ShipmentRow } from '../../api/console';
import { OperationForm, type OperationField } from '../../components/console/OperationForm';
import { dispatchControls, scanFields } from './dispatchRules';

const labels = { verify: '实物复核', load: '确认装车', unload: '确认卸车' };

export function CheckTrace({ shipment }: { shipment: ShipmentRow }) {
  return <Space direction="vertical" size={2}>
    {shipment.checks.map(event => <div key={event.revision}>
      <Tag>{labels[event.action]}</Tag>{event.actor} · {new Date(event.at).toLocaleString()}
      {event.transport_ref && ' · ' + event.transport_ref} {event.note}
      {event.observed?.map(item => <div key={item.line_no}>
        第 {item.line_no} 行 · {[item.sku, item.qty, item.packing_code, item.hu_code,
          item.lot_code, item.serial_no].filter(Boolean).join(' · ')}
      </div>)}
    </div>)}
    {!shipment.checks.length && (shipment.state === 'draft' ? '待实物复核' : '无复核记录')}
  </Space>;
}

type Props = { row: OutboundOrderRow; shipment: ShipmentRow; onChanged: () => void };

export function DispatchOperations({ row, shipment, onChanged }: Props) {
  const { action, canShip, canCancel, revision } = dispatchControls(row.dispatch_mode, shipment.checks);
  const shipmentKey = { shipment_id: shipment.id, check_revision: row.dispatch_mode === 'checked' ? revision : undefined };
  const contents = shipment.lines.map(item => {
    const line = row.lines.find(detail => detail.staged?.some(b => b.id === item.binding_id));
    return { item, line, staged: line?.staged?.find(b => b.id === item.binding_id) };
  });
  const fields: OperationField[] = [];
  if (action === 'verify') {
    for (const { item, staged, line } of contents) {
      for (const [key, caption] of scanFields(staged)) {
        const label = '第 ' + item.line_no + ' 行' + caption;
        fields.push({ name: item.line_no + '-' + key, label, rules: [{ required: true, message: '请填写' + label }],
          help: key === 'qty' ? '基本单位 ' + line?.uom : undefined,
          render: () => key === 'qty'
            ? <InputNumber stringMode min="0.0001" placeholder="现场实数" style={{ width: '100%' }} />
            : <Input maxLength={200} placeholder={'扫描' + caption} /> });
      }
    }
  } else if (action) {
    fields.push({ name: 'transport_ref', label: '运输交接标识', rules: [{ required: true, message: '请核实运输交接标识' }],
      render: () => <Input maxLength={120} placeholder={action === 'load' ? '填写实际交接单号' : '再次输入原交接单号'} /> });
  }
  if (action) fields.push({ name: 'note', label: action === 'unload' ? '卸车原因' : '现场说明（可选）',
    rules: [{ required: action === 'unload', message: '请记录卸车原因' }], render: () => <Input maxLength={500} /> });
  const title = action && labels[action] + ' ' + shipment.shipment_no;
  return <Space wrap>
    {action && title && (action === 'verify' && contents.some(c => !c.staged || !c.line)
      ? <Alert type="warning" message="未找到对应暂存实物，请刷新核对。" />
      : <OperationForm key={revision} capabilityId="CAP-OUT-019" title={title} buttonLabel={title}
        buttonProps={{ size: 'small', type: action === 'unload' ? 'default' : 'primary' }}
        base={{ action, revision, shipment_id: shipment.id }} fields={fields}
        description={action === 'verify' ? '按发运行逐项扫描实物并录入实数。复核不扣库存。'
          : action === 'load' ? '完成实际装车后再登记。发出时另行确认发运。'
          : '确认已卸回本批全部实物。继续发运前须重新复核。'}
        payload={values => action !== 'verify' ? values : ({
          note: values.note || undefined, observed: contents.map(({ item, staged }) => ({
            line_no: item.line_no, ...Object.fromEntries(scanFields(staged).map(([key]) =>
              [key, String(values[item.line_no + '-' + key]).trim()])),
          })),
        })} onDone={onChanged} />)}
    {canShip && <OperationForm capabilityId="CAP-OUT-005" title={'发运 ' + shipment.shipment_no}
      buttonLabel={'发运 ' + shipment.shipment_no} buttonProps={{ type: 'primary', size: 'small' }}
      base={shipmentKey}
      description={<>请逐项核对以下实物与发运单。发运后只能通过退货处理。
        {contents.map(({ item, line, staged }) => <div key={item.line_no}>
          {line?.sku} · {staged?.packing_code ?? staged?.hu_code ?? '散件'} · {item.qty} {line?.uom}
        </div>)}</>}
      fields={[]} onDone={onChanged} />}
    {canCancel && <OperationForm capabilityId="CAP-OUT-005" title={'撤销草稿 ' + shipment.shipment_no}
      buttonLabel={'撤销草稿 ' + shipment.shipment_no} buttonProps={{ size: 'small' }}
      base={{ action: 'cancel_draft', ...shipmentKey }}
      description="撤销后解除发运关联，保留封箱和原订单预占。"
      fields={[{ name: 'reason', label: '原因', rules: [{ required: true }] }]} onDone={onChanged} />}
  </Space>;
}
