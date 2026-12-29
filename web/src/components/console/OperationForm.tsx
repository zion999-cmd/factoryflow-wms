/**
 * One way to perform a business operation from a console screen (P0006.3 §4.3/§4.4).
 *
 * `OperationForm` collects the fields a capability needs, submits them through the shared
 * submission lifecycle (stable `command_ref`, unknown outcome stays unknown), and reports what
 * really happened:
 *
 * - `done` - the server executed it; the screen reloads the *server's* facts;
 * - `duplicate` - this exact submission is already answered; nothing new was created;
 * - `unknown` - the outcome is genuinely unknown and the reference stays queryable;
 * - `refused` - the server refused it, with its own reason.
 *
 * A screen must never turn any of these into "成功" on its own.
 */
import { Alert, Button, Form, Modal, Space, Typography, message } from 'antd';
import type { FormInstance, FormProps } from 'antd';
import { useState, type ReactNode } from 'react';
import { ApiError, describeError } from '../../api/errors';
import { useSubmission } from '../../api/submission';
import { commandRefInPayload, useCapabilityDescription } from '../../api/describe';
import { newCommandRef, pendingRefFor, pendingRefForIgnoringRef } from '../../api/commands';
import { BusinessReason, classification } from './BusinessReason';
import { useSession } from '../../app/session-context';

export interface OperationField {
  name: string;
  label: string;
  /** render a custom control; receives the form instance for dependent fields */
  render?: (form: FormInstance) => ReactNode;
  rules?: FormProps['requiredMark'] extends never ? never : { required?: boolean; message?: string; whitespace?: boolean }[];
  initialValue?: unknown;
  help?: string;
}

export interface OperationFormProps {
  capabilityId: string;
  title: string;
  fields: OperationField[];
  /** fixed payload merged under the form values (document id and friends) */
  base?: Record<string, unknown>;
  /** transform form values into the capability payload */
  payload?: (values: Record<string, unknown>) =>
    Record<string, unknown> | Promise<Record<string, unknown>>;
  /** Resolve a current server preview. null hands the proposal off to independent approval. */
  preview?: (data: Record<string, unknown>) => Promise<Record<string, unknown> | null>;
  /** extra payload requiring an approval token */
  approvalToken?: string;
  onDone?: (result: unknown) => void;
  buttonLabel?: string;
  buttonProps?: { size?: 'small' | 'middle' | 'large'; type?: 'primary' | 'default' | 'link';
    disabled?: boolean; danger?: boolean };
  description?: ReactNode;
  /** 弹窗关闭后清除旧值，下一次从刚重读的单据取得默认数量。 */
  clearOnClose?: boolean;
}

export function OperationForm({
  capabilityId, title, fields, base, payload, approvalToken, onDone, buttonLabel = '执行',
  buttonProps, description, clearOnClose, preview,
}: OperationFormProps) {
  const [open, setOpen] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const [form] = Form.useForm();
  const { write, busy } = useSubmission();
  const { session, can, scopeGeneration } = useSession();
  const description_ = useCapabilityDescription(capabilityId);
  const reason = can('masterdata.read') && description_?.capability_id === capabilityId
    ? classification(description_, base?.action) : undefined;
  const [failure, setFailure] = useState<string | null>(null);
  const [unknown, setUnknown] = useState<string | null>(null);

  const submit = async () => {
    setFailure(null);
    setUnknown(null);
    const {business_reason: choice, ...values} = await form.validateFields();
    // A payload may need a server round-trip first (an impact preview, for instance); a refusal
    // it raises is shown as the failure and nothing is submitted.
    let body: Record<string, unknown>;
    try {
      body = payload ? await payload(values) : { ...values };
      if (preview) {
        setPreparing(true);
        const reviewed = await preview({...base, ...body});
        if (!reviewed) {
          setOpen(false);
          form.resetFields();
          return;
        }
        body = reviewed;
      }
    } catch (cause) {
      setFailure(describeError(cause));
      return;
    } finally {
      setPreparing(false);
    }
    const merged = { ...(base ?? {}), ...body } as Record<string, unknown>;
    if (choice && reason) {
      merged.business_reason = { group: choice.group, code: choice.code, version: choice.version };
    }
    const principal = session?.principal_id ?? 'anonymous';
    // Contracts that take the reference inside the payload must receive the *same* reference as
    // the envelope, and a retry must reuse it - otherwise a lost response would be re-posted as a
    // different command. The contract itself says whether the field belongs there.
    let commandRef: string | undefined;
    let outgoing = merged;
    if (commandRefInPayload(description_)) {
      commandRef = (merged.command_ref as string | undefined)
        ?? pendingRefForIgnoringRef(principal, capabilityId, merged)
        ?? pendingRefFor(principal, capabilityId, merged)
        ?? newCommandRef('web');
      outgoing = { ...merged, command_ref: commandRef };
    }
    const outcome = await write(capabilityId, outgoing,
      { ...(approvalToken ? { approvalToken } : {}),
        ...(commandRef ? { commandRef } : {}) });
    if (outcome.kind === 'done') {
      message.success(`${title}：已完成`);
      setOpen(false);
      form.resetFields();
      onDone?.(outcome.record.result);
      return;
    }
    if (outcome.kind === 'duplicate') {
      message.info('正在提交，请等待原操作结果。');
      return;
    }
    if (outcome.kind === 'unknown') {
      setUnknown(outcome.record.commandRef);
      return;
    }
    const error = outcome.error;
    setFailure(error instanceof ApiError ? `${describeError(error)}${reasonOf(error)}`
      : describeError(error));
  };

  return (
    <>
      <Button {...buttonProps} onClick={() => setOpen(true)} disabled={buttonProps?.disabled}>
        {buttonLabel}
      </Button>
      <Modal
        open={open}
        title={title}
        onCancel={() => setOpen(false)}
        onOk={() => void submit()}
        okText="提交"
        confirmLoading={busy || preparing}
        closable={!preparing} maskClosable={!preparing} keyboard={!preparing}
        cancelButtonProps={{disabled:preparing}}
        destroyOnClose
        width={640}
      >
        {description && (
          <Typography.Paragraph type="secondary" style={{ fontSize: 13 }}>
            {description}
          </Typography.Paragraph>
        )}
        <Form form={form} layout="vertical" size="small" clearOnDestroy={clearOnClose}>
          {fields.map((field) => (
            <Form.Item key={field.name} name={field.name} label={field.label}
              rules={field.rules} initialValue={field.initialValue} extra={field.help}>
              {field.render ? field.render(form) : <input className="ant-input" />}
            </Form.Item>
          ))}
          {reason && <BusinessReason key={scopeGeneration + ':' + reason.group} {...reason}/>}
        </Form>
        {failure && <Alert type="error" showIcon message="操作被拒绝" description={failure} />}
        {unknown && (
          <Alert
            type="warning"
            showIcon
            message="提交结果未知"
            description={(
              <Space direction="vertical" size={2}>
                <span>
                  本次提交编号 <Typography.Text code>{unknown}</Typography.Text>{' '}
                  已保留。结果未确认时请勿重复提交：稍后可在页面顶部「待确认提交」中查询。
                </span>
                <span>在查询到明确结果之前，请勿把页面数字当作已生效。</span>
              </Space>
            )}
          />
        )}
      </Modal>
    </>
  );
}

function reasonOf(error: ApiError): string {
  const details = (error as unknown as { details?: Record<string, unknown> }).details;
  if (details && typeof details === 'object') {
    const reason = (details as Record<string, unknown>).reason;
    if (typeof reason === 'string') return `（原因：${reason}）`;
  }
  return '';
}
