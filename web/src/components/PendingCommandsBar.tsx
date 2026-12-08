import { Alert, Button, Space, Tag } from 'antd';
import { useCallback, useEffect, useState } from 'react';
import { useSession } from '../app/session-context';
import { describeError } from '../api/errors';
import { lookupCommand } from '../api/commands';
import {
  clearPendingForPrincipal,
  onPendingChanged,
  pendingForPrincipal,
} from '../api/submission';

/**
 * The bar that owns "we do not know whether that write landed".
 *
 * A write whose response never arrived is *not* a failure and not a success. It stays here until
 * the operator asks the server what happened to that exact `command_ref`; only then does the
 * screen allow the data to be reloaded as fact.
 */
export function PendingCommandsBar() {
  const { token, session, scopeGeneration } = useSession();
  const principal = session?.principal_id ?? 'anonymous';
  const [refs, setRefs] = useState<string[]>(() => pendingForPrincipal(principal));
  const [checking, setChecking] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  const refresh = useCallback(() => setRefs(pendingForPrincipal(principal)), [principal]);

  useEffect(() => {
    refresh();
    return onPendingChanged(refresh);
  }, [refresh, token, scopeGeneration]);

  if (refs.length === 0) return null;

  async function check(commandRef: string) {
    setChecking(commandRef);
    setNote(null);
    try {
      const lookup = await lookupCommand(token, commandRef);
      if (lookup) {
        clearPendingForPrincipal(principal, commandRef);
        setNote(`命令 ${commandRef.slice(0, 12)} 已由服务端执行，页面数据可刷新确认。`);
        window.dispatchEvent(new Event('ffwms:reload'));
      } else {
        setNote(`命令 ${commandRef.slice(0, 12)} 尚未到达服务端：可以安全地用同一引用重试。`);
      }
    } catch (cause) {
      setNote(describeError(cause));
    } finally {
      setChecking(null);
    }
  }

  return (
    <Alert
      type="warning"
      showIcon
      style={{ margin: '0 0 12px' }}
      message={(
        <Space wrap>
          <span>有 {refs.length} 条业务提交结果未知（网络中断）：</span>
          {refs.map((ref) => (
            <Tag key={ref} color="orange">{ref.slice(0, 12)}</Tag>
          ))}
        </Space>
      )}
      description={note ?? '未知结果不会被自动重试。请先查询命令，再决定是否用同一引用重新提交。'}
      action={(
        <Space direction="vertical">
          {refs.map((ref) => (
            <Space key={ref}>
              <Button size="small" type="primary" loading={checking === ref}
                onClick={() => void check(ref)}>
                查询结果
              </Button>
              <Button size="small" onClick={() => clearPendingForPrincipal(principal, ref)}>
                放弃
              </Button>
            </Space>
          ))}
        </Space>
      )}
    />
  );
}
