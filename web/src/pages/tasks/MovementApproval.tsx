import { Alert, Button, Input, Modal, Space, message } from 'antd';
import { useState } from 'react';
import { listApprovals, getApproval } from '../../api/client';
import { describeError } from '../../api/errors';
import { useSubmission } from '../../api/submission';
import { useSession } from '../../app/session-context';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { ApprovalAction } from '../../components/console/ApprovalAction';
import type { TaskRow } from '../../api/console';

const actions = {
  mark_lost: ['标记丢失', '冻结仍在途且未交付的实物，不扣减库存。'],
  write_off_loss: ['核销损失', '只按原任务已判定的损失过账。'],
  restore_loss: ['找回并恢复', '按已核销且尚未找回的数量，在原仓实际库位恢复。'],
  compensate: ['移库补偿', '按实绩反向过账，保留原流水。'],
};
export type MovementAction = keyof typeof actions;

export function MovementApproval({ row, action, done }: {
  row: TaskRow; action: MovementAction; done: () => void;
}) {
  const { token, can } = useSession();
  const { write } = useSubmission();
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState('');
  const [location, setLocation] = useState<number | null>(null);
  const [qty, setQty] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [binding, setBinding] = useState<{ payload: Record<string, unknown>; id?: string }>();
  const compensation = action === 'compensate';
  const restore = action === 'restore_loss';
  const cap = compensation ? 'CAP-MV-002' : 'CAP-TASK-005';
  const [title, description] = actions[action];
  if (!can(compensation ? 'task.compensate' : 'task.execute')) return null;

  const resume = async () => {
    setBusy(true);
    setError('');
    try {
      for (let offset = 0; ; offset += 100) {
        const page = await listApprovals(token, { capability_id: cap, view: 'mine', limit: 100, offset });
        const prior = page.approvals.find(a => ['requested', 'approved'].includes(a.status)
          && a.task_review?.task_no === row.task_no && (compensation || a.task_review.action === action)
          && a.subject?.task_id === row.id);
        if (prior) {
          const result = await getApproval(token, prior.approval_id);
          if (result.subject?.task_id !== row.id || result.capability_id !== cap
            || (!compensation && result.subject.action !== action)) throw new Error('原申请与任务不一致');
          setBinding({ payload: result.subject, id: result.approval_id });
          return;
        }
        if (offset + page.approvals.length >= page.total || !page.approvals.length) break;
      }
      setError('未找到本人的待审或已批准申请，请核对原任务和审批记录。');
    } catch (cause) { setError(describeError(cause)); }
    finally { setBusy(false); }
  };

  return <>
    <Button size="small" danger onClick={() => {
      setReason(''); setQty(''); setLocation(null); setBinding(undefined); setError(''); setOpen(true);
    }}>{title}（需审批）</Button>
    <Modal open={open} title={title + ' · ' + row.task_no} footer={null} destroyOnClose
      onCancel={() => setOpen(false)} closable={!busy} maskClosable={false} keyboard={!busy}>
      <Space direction="vertical" style={{ width: '100%' }}>
        <Alert type="info" message={description} />
        {!binding ? <>
          <Input.TextArea placeholder="处置依据（至少三字）" value={reason} maxLength={200}
            onChange={e => setReason(e.target.value)} />
          {restore && <>
            <ObjectPicker kind="location" placeholder="选择实际找回库位" warehouseId={row.warehouse_id}
              value={location} onChange={setLocation} />
            <Input placeholder="本次找回数量" value={qty} onChange={e => setQty(e.target.value.trim())} />
          </>}
          <Space>
            <Button onClick={() => void resume()} loading={busy}>继续本人申请</Button>
            <Button type="primary" disabled={busy || reason.trim().length < 3 || (restore &&
              (!location || !/^\d+(\.\d{1,4})?$/.test(qty) || Number(qty) <= 0))}
              onClick={() => { setError(''); setBinding({ payload: {
                task_id: row.id, reason: reason.trim(), ...(!compensation && { action }),
                ...(restore && { location_id: location, qty }),
              } }); }}>核对申请</Button>
          </Space>
        </> : <>
          <div>处置依据 {String(binding.payload.reason ?? '未登记')}</div>
          {restore && <><div>找回数量 {String(binding.payload.qty ?? '全部可恢复余量')}</div>
            <ObjectPicker kind="location" warehouseId={row.warehouse_id} disabled
              value={Number(binding.payload.location_id)} /></>}
          <ApprovalAction key={action + '-' + row.id} capabilityId={cap} payload={binding.payload}
            resumeId={binding.id} label="申请独立审批" executeLabel={'批准后' + title}
            onExecute={async (approvalToken, payload) => {
              if (busy) return;
              setBusy(true);
              try {
                const result = await write(cap, payload, { approvalToken });
                if (result.kind === 'done') { setOpen(false); message.success(title + '已完成'); done(); }
                else setError(result.kind === 'refused' ? describeError(result.error) :
                  '执行结果待核实，请查提交记录与原任务，勿重新申请。');
              } finally { setBusy(false); }
            }} />
        </>}
        {error && <Alert type="warning" message={error} />}
      </Space>
    </Modal>
  </>;
}
