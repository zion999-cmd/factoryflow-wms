/**
 * The unified approval interaction (P0006.3 §10 / §15).
 *
 * A high-risk operation has four separate facts and the console keeps them separate:
 *
 * 1. **request** - the operator asks for an approval *for this exact payload*; the server signs the
 *    scope so a later edit cannot ride on it;
 * 2. **decision** - an *independent* principal approves or refuses (duty separation is the server's
 *    rule, not the button's);
 * 3. **execution** - back on the business object, the operator executes with the approval; the
 *    approval is consumed inside the same transaction as the business change;
 * 4. **audit** - the approval id, decision and consumption stay queryable.
 *
 * The operator never copies a token between screens: the request lives on the object it belongs to,
 * and `ApprovalAction` polls its state until it is executable (or refused/expired).
 */
import { Alert, Button, Modal, Popconfirm, Space, Tag, Timeline, Typography, message } from 'antd';
import { Link } from 'react-router-dom';
import { FlowProgress } from './FlowProgress';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useSession } from '../../app/session-context';
import { describeError } from '../../api/errors';
import {
  decideApproval, getApproval, requestApproval, revokeApproval,
} from '../../api/client';
import type { ApprovalDetail } from '../../api/types';
import { useSubmission } from '../../api/submission';
import {
  commandRefInPayload, describeCapability, useCapabilityDescription,
} from '../../api/describe';
import { newCommandRef } from '../../api/commands';

export type ApprovalPhase = 'idle' | 'requested' | 'approved' | 'consumed' | 'refused'
  | 'expired' | 'revoked' | 'incomplete';

export function phaseOf(status: string | undefined, executable?: boolean): ApprovalPhase {
  if (status === 'approved' && executable === false) return 'incomplete';
  switch (status) {
    case undefined:
      return 'idle';
    case 'requested':
      return 'requested';
    case 'approved':
      return 'approved';
    case 'consumed':
      return 'consumed';
    case 'refused':
    case 'rejected':
      return 'refused';
    case 'expired':
      return 'expired';
    case 'revoked':
      return 'revoked';
    default:
      return 'idle';
  }
}

const PHASE_TEXT: Record<ApprovalPhase, string> = {
  incomplete: '审批范围不完整，请撤销并重新申请',
  idle: '未申请',
  requested: '待独立审批',
  approved: '已批准，可执行',
  consumed: '已执行并核销',
  refused: '已拒绝',
  expired: '已过期',
  revoked: '已撤销',
};

/**
 * One approval for one business payload. `capabilityId` + `payload` are the *same* values the
 * execution will send, so the approval cannot be replayed against a different scope.
 */
export function useApproval(capabilityId: string, payload: Record<string, unknown> | null) {
  // Some high-risk capabilities carry the idempotency reference **inside** the payload. The
  // approval must be requested for that same reference, otherwise the approval and the execution
  // describe different commands (and the server refuses the request outright).
  const description = useCapabilityDescription(capabilityId);
  const needsRef = commandRefInPayload(description);
  const boundPayload = payload === null ? null : (needsRef
    ? { ...payload, command_ref: payload.command_ref
        ?? newCommandRef('approval') }
    : payload);
  const { token, session } = useSession();
  const [approval, setApproval] = useState<ApprovalDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const key = payload === null ? null : JSON.stringify(payload);
  const requested = useRef<string | null>(null);

  const refresh = useCallback(async (approvalId: string) => {
    try {
      const detail = await getApproval(token, approvalId);
      setApproval(detail);
      return detail;
    } catch (cause) {
      setError(describeError(cause));
      return null;
    }
  }, [token]);

  // A request survives a reload: the business object's own approvals are listed below, so an
  // operator can come back to the object and continue. Nothing is kept in a hidden field.
  const request = useCallback(async () => {
    if (!token || boundPayload === null) return;
    setBusy(true);
    setError(null);
    try {
      // The contract decides whether the reference belongs in the payload. If its description has
      // not arrived yet, ask for it *now* rather than sending a payload the server will refuse.
      let outgoing = boundPayload;
      if (description === null) {
        const loaded = await describeCapability(token, capabilityId);
        if (commandRefInPayload(loaded) && outgoing.command_ref === undefined) {
          outgoing = { ...outgoing, command_ref: newCommandRef('approval') };
        }
      }
      const created = await requestApproval(token, capabilityId, outgoing);
      requested.current = created.approval_id;
      await refresh(created.approval_id);
      message.info('已提交审批申请：需要另一位有审批权限的同事批准');
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token, capabilityId, key, refresh]);

  // Poll while waiting for the independent decision; stop as soon as it is decided.
  useEffect(() => {
    const id = approval?.approval_id;
    if (!id) return;
    const phase = phaseOf(approval?.status);
    if (phase !== 'requested') return;
    const timer = window.setInterval(() => void refresh(id), 4000);
    return () => window.clearInterval(timer);
  }, [approval?.approval_id, approval?.status, refresh]);

  const decide = useCallback(async (approve: boolean, note?: string) => {
    if (!approval) return;
    setBusy(true);
    try {
      await decideApproval(token, approval.approval_id, approve, note, approval.flow?.version);
      await refresh(approval.approval_id);
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  }, [approval, token, refresh]);

  const revoke = useCallback(async () => {
    if (!approval) return;
    setBusy(true);
    try {
      await revokeApproval(token, approval.approval_id);
      await refresh(approval.approval_id);
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  }, [approval, token, refresh]);

  const phase = phaseOf(approval?.status, approval?.executable);
  const mine = approval?.requested_by === session?.principal_id;
  return {
    approval, error, busy, phase, mine,
    request, refresh, decide, revoke,
    /** the value the execution sends as `approval_token` */
    token: phase === 'approved' ? approval?.approval_id ?? null : null,
    /** the payload the approval was requested for - the execution must send exactly this */
    boundPayload,
  };
}

export interface ApprovalActionProps {
  capabilityId: string;
  /** the exact payload the execution will send */
  payload: Record<string, unknown> | null;
  label: string;
  description?: string;
  /** the operation executed once approved; it must send the approved payload */
  onExecute: (approvalToken: string, approvedPayload: Record<string, unknown>) => Promise<void> | void;
  executeLabel?: string;
  resumeId?: string;
}

/**
 * Request → (independent approval) → execute, on the business object itself.
 *
 * The page shows the *real* status: waiting, approved by whom, refused, expired. Nothing here
 * fabricates an approval, and execution stays blocked until the server says it is executable.
 */
export function ApprovalAction({
  capabilityId, payload, label, description, onExecute, executeLabel = '执行', resumeId,
}: ApprovalActionProps) {
  const {
    approval, error, busy, phase, request, decide, revoke, refresh, token: approvalToken, boundPayload,
  } = useApproval(capabilityId, payload);
  const { session } = useSession();

  useEffect(() => {
    if (resumeId) void refresh(resumeId);
  }, [resumeId, refresh]);
  if (payload === null) return null;
  if (resumeId && !approval) return <Typography.Text>{error ?? '正在恢复本人申请…'}</Typography.Text>;

  return (
    <Space direction="vertical" size={6} style={{ width: '100%' }}>
      <FlowProgress flow={approval?.flow} />
      <Space wrap>
        <Tag color={phase === 'approved' ? 'green' : phase === 'requested' ? 'gold'
          : phase === 'consumed' ? 'purple' : phase === 'refused' ? 'red' : 'default'}>
          {PHASE_TEXT[phase]}
        </Tag>
        {approval && (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            审批 {approval.approval_id.slice(0, 8)}… · 申请人 {approval.requested_by}
            {approval.decided_by ? ` · 批准人 ${approval.decided_by}` : ''}
          </Typography.Text>
        )}
        {phase === 'idle' && (
          <Button size="small" loading={busy} onClick={() => void request()}>{label}</Button>
        )}
        {phase === 'approved' && approvalToken && (
          <Button size="small" type="primary" loading={busy}
            onClick={() => void onExecute(approvalToken, boundPayload ?? payload!)}>
            {executeLabel}
          </Button>
        )}
        {phase === 'requested' && approval?.flow && approval.requested_by !== session?.principal_id &&
          <Link to={'/approvals/'+approval.approval_id}>查看签核依据并处理</Link>}
        {phase === 'requested' && !approval?.flow && approval?.requested_by !== session?.principal_id && (
          <>
            <Button size="small" type="primary" loading={busy}
              onClick={() => void decide(true)}>批准</Button>
            <Button size="small" danger loading={busy}
              onClick={() => void decide(false)}>拒绝</Button>
          </>
        )}
        {(phase === 'requested' || phase === 'incomplete') && (
          <Popconfirm title="撤销这份审批申请？" onConfirm={() => void revoke()}>
            <Button size="small" type="link">撤销申请</Button>
          </Popconfirm>
        )}
        {approval && (
          <Button size="small" type="link" onClick={() => void request()}>
            {phase === 'refused' || phase === 'expired' || phase === 'revoked'
              ? '重新申请' : '再申请一份'}
          </Button>
        )}
      </Space>
      {phase === 'requested' && (
        <Alert type="info" showIcon style={{ padding: '4px 8px' }}
          message="等待独立审批"
          description="职责分离由系统强制：申请人不能批准自己的申请。批准后回到这里直接执行，无需复制审批号。" />
      )}
      {phase === 'consumed' && (
        <Timeline
          style={{ fontSize: 12 }}
          items={[
            { children: `申请：${approval?.requested_at ?? '—'}` },
            { children: `批准：${approval?.decided_by ?? '—'} ${approval?.decided_at ?? ''}` },
            { children: `核销：${approval?.consumed_by ?? '—'} ${approval?.consumed_at ?? ''}` },
          ]}
        />
      )}
      {description && (
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>{description}</Typography.Text>
      )}
      {error && <Alert type="error" showIcon message={error} />}
    </Space>
  );
}

/**
 * A high-risk operation that has **no object yet**: the operator describes it, asks for approval,
 * and only then executes. The document exists after execution, not before, because the capability
 * itself refuses to create a draft without an approval - so the screen must not pretend otherwise.
 */
export function ApprovalWorkflowForm({
  capabilityId, title, buttonLabel, buildPayload, description, onDone,
}: {
  capabilityId: string;
  title: string;
  buttonLabel: string;
  /** built from the operator's input; `null` means "not ready yet" */
  buildPayload: () => Record<string, unknown> | null;
  description?: string;
  onDone?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [payload, setPayload] = useState<Record<string, unknown> | null>(null);
  const { write } = useSubmission();
  return (
    <>
      <Button size="small" onClick={() => setOpen(true)}>{buttonLabel}</Button>
      <Modal open={open} title={title} footer={null} onCancel={() => setOpen(false)} width={720}
        destroyOnClose>
        <Space direction="vertical" style={{ width: '100%' }} size={10}>
          <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
            {description}
          </Typography.Paragraph>
          <Space wrap>
            <Button size="small" type="primary" onClick={() => setPayload(buildPayload())}>
              生成申请内容
            </Button>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {payload ? '内容已锁定：审批绑定这份内容，改动需要重新申请。' : '先填写，再生成申请内容。'}
            </Typography.Text>
          </Space>
          <ApprovalAction
            capabilityId={capabilityId}
            payload={payload}
            label="申请审批"
            executeLabel="批准后执行"
            onExecute={async (approvalToken) => {
              if (!payload) return;
              const outcome = await write(capabilityId, payload, { approvalToken });
              if (outcome.kind === 'done') {
                setOpen(false);
                onDone?.();
              }
            }}
          />
        </Space>
      </Modal>
    </>
  );
}
