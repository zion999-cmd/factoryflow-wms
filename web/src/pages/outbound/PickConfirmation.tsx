import { Input, InputNumber, Select } from 'antd';
import type { DocumentLine, TaskRow } from '../../api/console';
import { OperationForm } from '../../components/console/OperationForm';
import { shortReasons, pendingPicks } from './pickEvidence';

export function PickConfirmation({ task, onDone }: { task: TaskRow; onDone: () => void }) {
  const pending = pendingPicks(task.lines);
  if (!pending.length) return null;
  const lineLabel = (line: DocumentLine) =>
    '第 ' + line.line_no + ' 行 · ' + line.sku + ' · ' + (line.from_code ?? '来源待核实') + ' · ' + line.qty + ' ' + line.uom;
  return <OperationForm key={task.id + '-' + pending.map(line => line.line_no).join('-')}
    capabilityId="CAP-OUT-004" title={'拣货确认 ' + task.task_no} buttonLabel="拣货确认"
    buttonProps={{ size: 'small' }} base={{ task_id: task.id }}
    description="按现场实拣量确认本行，随后单独过账。短拣时原单保留未拣预占，发现损坏应另行隔离。"
    fields={[
      { name: 'line_no', label: '未确认行', initialValue: pending[0]?.line_no,
        rules: [{ required: true, message: '请选择未确认的任务行' }],
        render: form => <Select options={pending.map(line => ({ value: line.line_no, label: lineLabel(line) }))}
          onChange={value => form.setFieldsValue({
            qty: pending.find(line => line.line_no === value)?.qty,
            scan: undefined, short_reason: undefined, note: undefined,
          })} /> },
      { name: 'qty', label: '实拣数量', initialValue: pending[0]?.qty,
        rules: [{ required: true, message: '请核实数量' }],
        render: () => <InputNumber min="0.0001" stringMode placeholder="实拣数量" style={{ width: 180 }} /> },
      { name: 'scan', label: '实物序列号（序列受控必填）',
        render: () => <Input maxLength={200} placeholder="扫描实物序列号" /> },
      { name: 'short_reason', label: '短拣原因（仅短拣时选择）',
        render: () => <Select allowClear placeholder="未核实则保留未知"
          options={Object.entries(shortReasons).map(([value, label]) => ({ value, label }))} /> },
      { name: 'note', label: '现场说明（可选）', render: () => <Input maxLength={500} /> },
    ]}
    payload={values => {
      const line = pending.find(item => item.line_no === values.line_no);
      const scan = String(values.scan ?? '').trim();
      if (!line) throw new Error('任务行已变化，请刷新后重试。');
      if (line.serial_required && !scan) throw new Error('该物料按序列号管理，请扫描实物。');
      return { line_no: line.line_no, qty: String(values.qty), short_reason: values.short_reason,
        note: values.note || undefined, evidence: scan ? [{ kind: 'scan', value: scan }] : undefined };
    }}
    onDone={onDone} />;
}
