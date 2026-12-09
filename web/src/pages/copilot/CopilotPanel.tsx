import { Alert, Button, Card, Divider, Empty, Input, Space, Tag, Typography } from 'antd';
import { useMemo, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { useSession } from '../../app/session-context';
import { NAV_ITEMS } from '../../app/navigation';
import { COPILOT_RUNTIME_STATUS, type CopilotContext } from '../../copilot/context';
import { useSyncExternalStore } from 'react';
import { currentPageContext, subscribePageContext } from '../../copilot/page-context';
import { useDiscovery } from '../masterdata/lookups';

/**
 * The shared copilot surface (P0006.1 §11).
 *
 * It is deliberately *not* a fake chat: there is no model behind it yet, so the panel shows
 * the context it would send, the capabilities the user may call, and an explicit "not
 * available" state. A fake answer here would be a lie about product capability.
 */
export function CopilotPanel() {
  const { session, scope } = useSession();
  const location = useLocation();
  const capabilities = useDiscovery();
  const [draft, setDraft] = useState('');

  const module = NAV_ITEMS.find((item) =>
    item.path === '/' ? location.pathname === '/' : location.pathname.startsWith(item.path));
  const pageContext = useSyncExternalStore(subscribePageContext, currentPageContext,
    () => null);
  const context: CopilotContext = useMemo(() => ({
    module: module?.key ?? 'dashboard',
    scope,
    console: pageContext ? {
      module: pageContext.module,
      document: pageContext.subject,
      row: pageContext.row,
      exception: pageContext.exception ?? null,
    } : undefined,
    capabilityIds: capabilities.map((row) => row.capability_id).slice(0, 40),
  }), [module, scope, capabilities, pageContext]);

  return (
    <div style={{ padding: 16 }}>
      <Alert type="info" showIcon message="AI Copilot：交互架构已就位，模型运行时尚未接入"
        description={COPILOT_RUNTIME_STATUS.reason} />
      <Card variant="outlined" style={{ marginTop: 12 }} title="将发送给 Copilot 的上下文（真实数据）">
        <Space direction="vertical" style={{ width: '100%' }}>
          <div>
            <Typography.Text type="secondary">当前模块：</Typography.Text>
            <Tag>{module?.label ?? '未匹配'}</Tag>
          </div>
          <div>
            <Typography.Text type="secondary">业务作用域：</Typography.Text>
            <Tag>仓库 {scope.warehouseId ?? '未选择'}</Tag>
            <Tag>货主 {scope.ownerId ?? '全部'}</Tag>
          </div>
          <div>
            <Typography.Text type="secondary">当前用户：</Typography.Text>
            <Tag>{session?.principal_id}</Tag>
            {session?.global_scope && <Tag color="blue">全局</Tag>}
          </div>
          <Divider style={{ margin: '8px 0' }} />
          <div>
            <Typography.Text type="secondary">
              该用户可调用的能力（服务端发现结果，共 {capabilities.length} 个）：
            </Typography.Text>
            <div style={{ marginTop: 6, maxHeight: 180, overflow: 'auto' }}>
              {capabilities.slice(0, 40).map((row) => (
                <Tag key={row.capability_id}>{row.capability_id}</Tag>
              ))}
            </div>
          </div>
          <pre style={{ background: '#fafafa', padding: 10, borderRadius: 6, fontSize: 12 }}>
            {JSON.stringify(context, null, 2)}
          </pre>
        </Space>
      </Card>
      <Card variant="outlined" style={{ marginTop: 12 }} title="交互（当前只接受查询类意图）">
        <Input.TextArea rows={3} value={draft} onChange={(event) => setDraft(event.target.value)}
          placeholder="例如：这个仓库现在有多少待上架任务？" />
        <Button type="primary" style={{ marginTop: 8 }} disabled
          title="模型运行时未接入（P0006.5）">
          发送（未启用）
        </Button>
        <Typography.Paragraph type="secondary" style={{ marginTop: 8, fontSize: 12 }}>
          未启用是明确的：本阶段不接入 LLM，也不会用脚本回复冒充 AI 回答。
          超时与模型输出都不会被当作业务事实；任何执行必须经审批并由服务端过账。
        </Typography.Paragraph>
      </Card>
      <Card variant="outlined" style={{ marginTop: 12 }} title="能力边界">
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={
          <span>
            Copilot 不会获得超出当前用户授权的权限；数据库与库存事实不直连。
            后续设计见 <Link to="/approvals">审批中心</Link> 与 P0006.5 文档。
          </span>
        } />
      </Card>
    </div>
  );
}
