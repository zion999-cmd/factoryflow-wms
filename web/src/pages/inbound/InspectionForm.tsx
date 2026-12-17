import { Select } from 'antd';
import { useState } from 'react';
import type { StockRow } from '../../api/console';
import { OperationForm } from '../../components/console/OperationForm';
import { inspectionBody, methods } from './inspectionFacts';

const required = [{ required: true, message: '请按实际检验情况填写' }];

export function InspectionForm({ row, onChanged }: { row: StockRow; onChanged: () => void }) {
  const [method, setMethod] = useState('percent');
  return (
    <OperationForm
      capabilityId="CAP-RET-005"
      title={`登记检验 · ${row.sku} · ${row.location_code}`}
      buttonLabel="登记抽检或全检"
      buttonProps={{ type: 'primary', size: 'small' }}
      base={{ identity_id: row.identity_id, location_id: row.location_id }}
      description={`本次只判定所填受检量，其余继续待检。样品中有不合格品时，整段受检量须隔离。当前待检 ${row.on_hand} ${row.uom}。`}
      fields={[
        { name: 'qty', label: '本次受检量', initialValue: row.on_hand, rules: required },
        { name: 'method', label: '取样方式', initialValue: method, rules: required,
          render: () => <Select options={methods} onChange={setMethod} /> },
        ...(method === 'full' ? [] : method === 'fixed'
          ? [{ name: 'fixed', label: '计划取样量', rules: required }]
          : [{ name: 'percent', label: '取样比例（%）', rules: required,
            help: '按本次受检量计算，向上取到最小计量单位。' }]),
        { name: 'sampled', label: '实检量', rules: required },
        { name: 'defective', label: '不合格量', rules: required },
        { name: 'report', label: '检验凭据', rules: required },
        { name: 'reason', label: '检验说明', rules: required },
        { name: 'decision', label: '处置结论', rules: required,
          render: () => <Select placeholder="请选择处置结论" options={[
            { label: '合格放行', value: 'pass' }, { label: '不合格隔离', value: 'block' },
          ]} /> },
      ]}
      payload={inspectionBody}
      onDone={onChanged}
    />
  );
}
