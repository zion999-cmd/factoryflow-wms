import { Alert, Button, Space, Tag, Typography } from 'antd';
import { useCallback, useEffect, useState } from 'react';
import { useSession } from '../app/session-context';
import { describeSettlement, onPendingChanged, type Settlement } from '../api/submission';
import { forgetPending, pendingCommands, queryCommand } from '../api/commands';

/**
 * The bar that owns "we do not know whether that write landed".
 *
 * A write whose response never arrived is *not* a failure and not a success. It stays here until
 * the operator asks the server what happened to that exact `command_ref`. The four answers are
 * kept apart (executed / not found / denied / query failed), because only "executed" is an
 * answer about the business fact - a 404 only says this query found nothing.
 */
export function PendingCommandsBar() {
  const { token, session, scopeGeneration } = useSession();
  const principal = session?.principal_id ?? 'anonymous';
  const [rows, setRows] = useState(() => pendingCommands(principal));
  const [checking, setChecking] = useState<string | null>(null);
  const [notes, setNotes] = useState<Record<string, Settlement>>({});

  const refresh = useCallback(() => {
    const current = pendingCommands(principal);
    setRows(current);
    const alive = new Set(current.map((row) => row.commandRef));
    setNotes((notes) => Object.fromEntries(
      Object.entries(notes).filter(([ref]) => alive.has(ref)),
    ));
  }, [principal]);

  useEffect(() => {
    refresh();
    return onPendingChanged(refresh);
  }, [refresh, token, scopeGeneration]);

  if (rows.length === 0) return null;

  async function check(commandRef: string) {
    setChecking(commandRef);
    const query = await queryCommand(token, commandRef);
    const settlement: Settlement = query.state === 'executed'
      ? { kind: 'executed', commandRef, result: query.lookup.result }
      : query.state === 'not_found'
        ? { kind: 'not_found', commandRef }
        : query.state === 'denied'
          ? { kind: 'denied', commandRef, error: query.error }
          : { kind: 'failed', commandRef, error: query.error };
    setNotes((current) => ({ ...current, [commandRef]: settlement }));
    if (settlement.kind === 'executed') {
      // Settled: the reference is cleared and the pages are told to re-read real facts.
      forgetPending(commandRef);
      refresh();
      window.dispatchEvent(new Event('ffwms:reload'));
    }
    setChecking(null);
  }

  return (
    <Alert
      type="warning"
      showIcon
      style={{
        margin: '0 0 12px',
        // The operator needs this bar exactly while a form is still open ("did it save?").
        // A modal mask would otherwise hide it or swallow the click.
        position: 'relative',
        zIndex: 1200,
      }}
      message={(
        <Space wrap>
          <span>有 {rows.length} 条提交结果未确认（未收到响应）：</span>
          {rows.map((row) => (
            <Tag key={row.commandRef} color="orange">{row.commandRef.slice(0, 12)}</Tag>
          ))}
        </Space>
      )}
      description={(
        <Space direction="vertical" size={4}>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            未确认的结果不会被自动重试。请先查询，再决定是否用同一次提交重新发送。
          </Typography.Text>
          {Object.entries(notes).map(([ref, settlement]) => (
            <Typography.Text key={ref} style={{ fontSize: 12 }}
              type={settlement.kind === 'executed' ? 'success'
                : settlement.kind === 'not_found' ? 'warning' : 'danger'}>
              {ref.slice(0, 12)}：{describeSettlement(settlement)}
            </Typography.Text>
          ))}
        </Space>
      )}
      action={(
        <Space direction="vertical">
          {rows.map((row) => (
            <Space key={row.commandRef}>
              <Button size="small" type="primary" loading={checking === row.commandRef}
                onClick={() => void check(row.commandRef)}>
                查询结果
              </Button>
              <Button size="small" onClick={() => {
                forgetPending(row.commandRef);
                refresh();
              }}>
                放弃
              </Button>
            </Space>
          ))}
        </Space>
      )}
    />
  );
}
