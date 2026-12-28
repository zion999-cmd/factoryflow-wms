import { useMemo } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Button, Dropdown, Layout, Menu, Select, Space, Tag, Typography, message } from 'antd';
import { MenuFoldOutlined, MenuUnfoldOutlined, UserOutlined } from '@ant-design/icons';
import { useState } from 'react';
import { useSession } from '../app/session-context';
import { NAV_GROUPS, NAV_ITEMS } from '../app/navigation';
import { t } from '../i18n';
import { PendingCommandsBar } from '../components/PendingCommandsBar';

export function AppLayout({ children }: { children: React.ReactNode }) {
  const [collapsed, setCollapsed] = useState(false);
  const { session, scope, setScope, signOut, warehouses, owners } = useSession();
  const navigate = useNavigate();
  const location = useLocation();

  const items = useMemo(() => {
    const permissions = session?.permissions ?? [];
    return NAV_GROUPS.map((group) => ({
      key: group.key,
      type: 'group' as const,
      label: group.label,
      children: NAV_ITEMS.filter(
        (item) =>
          item.group === group.key &&
          (!item.permission || permissions.includes(item.permission)
            || (item.anyPermission ?? []).some((needed) => permissions.includes(needed))),
      ).map((item) => ({ key: item.path, label: item.label })),
    })).filter((group) => group.children.length > 0);
  }, [session]);

  const selectedKey = useMemo(() => {
    const match = NAV_ITEMS.filter((item) => item.path !== '/')
      .map((item) => item.path)
      .filter((path) => location.pathname.startsWith(path))
      .sort((a, b) => b.length - a.length)[0];
    return match ?? '/';
  }, [location.pathname]);

  const activeWarehouseLabel =
    warehouses.find((row) => row.id === scope.warehouseId)?.name ?? '未选择';
  const activeOwnerLabel = owners.find((row) => row.id === scope.ownerId)?.name ?? '全部';

  return (
    <Layout style={{ minHeight: '100vh' }}>
      <Layout.Sider collapsible collapsed={collapsed} trigger={null} width={232} theme="light">
        <div style={{ height: 56, display: 'flex', alignItems: 'center', padding: '0 16px' }}>
          <Typography.Text strong style={{ fontSize: 15 }}>
            {t('app.name')}
          </Typography.Text>
        </div>
        <Menu
          mode="inline"
          selectedKeys={[selectedKey]}
          items={items}
          onClick={({ key }) => navigate(key)}
          style={{ borderInlineEnd: 0 }}
        />
      </Layout.Sider>
      <Layout>
        <Layout.Header
          style={{
            background: '#fff',
            borderBottom: '1px solid #e6e8ec',
            paddingInline: 16,
            display: 'flex',
            alignItems: 'center',
            gap: 12,
          }}
        >
          <Button
            type="text"
            aria-label={collapsed ? '展开导航' : '收起导航'}
            icon={collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
            onClick={() => setCollapsed((value) => !value)}
          />
          <div className="ffwms-scope-bar">
            <Typography.Text type="secondary">{t('scope.warehouse')}</Typography.Text>
            <Select
              style={{ minWidth: 180 }}
              showSearch
              optionFilterProp="label"
              value={scope.warehouseId ?? undefined}
              placeholder="选择仓库"
              options={warehouses.map((row) => ({
                value: row.id,
                label: `${row.code} · ${row.name}`,
              }))}
              onChange={(value) => {
                // Switching scope reloads dependent queries; the pages read the scope from
                // this context, so nothing stale stays on screen.
                setScope({ ...scope, warehouseId: value });
                message.success(`${t('scope.switched')}：${activeWarehouseLabel}`);
              }}
            />
            <Typography.Text type="secondary">{t('scope.owner')}</Typography.Text>
            <Select
              style={{ minWidth: 180 }}
              showSearch
              optionFilterProp="label"
              value={scope.ownerId ?? undefined}
              placeholder={t('scope.all')}
              allowClear
              options={owners.map((row) => ({
                value: row.id,
                label: `${row.code} · ${row.name}`,
              }))}
              onChange={(value) => setScope({ ...scope, ownerId: value ?? null })}
            />
            {scope.ownerId === null && <Tag>{activeOwnerLabel}</Tag>}
          </div>
          <div style={{ marginInlineStart: 'auto' }}>
            <Space>
              {session?.global_scope && <Tag color="blue">全局作用域</Tag>}
              <Button onClick={() => navigate('/pda')}>现场作业</Button>
              <Dropdown
                menu={{
                  items: [
                    { key: 'password', label: t('auth.changePassword'),
                      onClick: () => navigate('/account/password') },
                    { key: 'logout', label: t('auth.logout'), onClick: () => void signOut() },
                  ],
                }}
              >
                <Button type="text" icon={<UserOutlined />}>
                  {session?.principal_id}
                </Button>
              </Dropdown>
            </Space>
          </div>
        </Layout.Header>
        <Layout.Content>
          <div key={location.state?.assistantReceipt ? location.key : 'page'} style={{ maxWidth: 1440, margin: '0 auto' }}>
            <PendingCommandsBar />
            {children}
          </div>
          <div style={{ padding: '0 20px 24px', color: '#8c8c8c', fontSize: 12 }}>
            {t('app.tagline')}
          </div>
        </Layout.Content>
      </Layout>
    </Layout>
  );
}
