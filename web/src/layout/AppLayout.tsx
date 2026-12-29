import { useEffect } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Button, Dropdown, Layout, Drawer, Grid, Select, Space, Tag, Typography, message } from 'antd';
import { MenuFoldOutlined, MenuUnfoldOutlined, UserOutlined } from '@ant-design/icons';
import { useState } from 'react';
import { useSession } from '../app/session-context';
import { ModuleIndex } from './ModuleIndex';
import { t } from '../i18n';
import { PendingCommandsBar } from '../components/PendingCommandsBar';

export function AppLayout({ children }: { children: React.ReactNode }) {
  const [collapsed, setCollapsed] = useState(false);
  const { session, scope, setScope, signOut, warehouses, owners } = useSession();
  const navigate = useNavigate();
  const location = useLocation();

  const narrow=Grid.useBreakpoint().lg===false;
  const [panel,show]=useState(false);
  const [focus,requestFocus]=useState(0);
  useEffect(()=>{
    function keyboard(e:KeyboardEvent){
      if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='k'&&!e.altKey&&!e.isComposing){
        if(document.querySelector('.ant-modal-wrap:not([style*="display: none"]),.ant-drawer-open,.assistantBox'))return;
        e.preventDefault();
        if(narrow)show(true);else setCollapsed(false);
        requestFocus(n=>n+1);
      }
    }
    window.addEventListener('keydown',keyboard);
    return()=>window.removeEventListener('keydown',keyboard);
  },[narrow]);
  const hidden=narrow?!panel:collapsed;
  const index=<ModuleIndex focus={focus} close={()=>show(false)}/>;
  const activeOwnerLabel = owners.find((row) => row.id === scope.ownerId)?.name ?? '全部';

  return (
    <Layout className="ffShell">
      {narrow?<Drawer title="岗位导航" placement="left" width={288} open={panel} onClose={()=>show(false)}
          styles={{body:{padding:0}}} destroyOnClose>{index}</Drawer>:
        <Layout.Sider className="ffRail" collapsed={collapsed} collapsedWidth={0} trigger={null} width={216}>
          {!collapsed&&index}
        </Layout.Sider>}
      <Layout className="ffArea">
        <Layout.Header className="ffHeader">
          <Button
            type="text"
            aria-label={hidden ? '展开导航' : '收起导航'}
            icon={hidden ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
            onClick={() => narrow ? show(!panel) : setCollapsed(value=>!value)}
          />
          <div className="ffwms-scope-bar">
            <Typography.Text type="secondary">{t('scope.warehouse')}</Typography.Text>
            <Select
              aria-label="当前仓库" popupMatchSelectWidth={false}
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
                message.success(`${t('scope.switched')}：${warehouses.find(row=>row.id===value)?.name??'未选择'}`);
              }}
            />
            <Typography.Text type="secondary">{t('scope.owner')}</Typography.Text>
            <Select
              aria-label="当前货主" popupMatchSelectWidth={false}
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
          <div className="ffAccount">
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
                <Button className="ffUser" type="text" icon={<UserOutlined />}>
                  {session?.principal_id}
                </Button>
              </Dropdown>
            </Space>
          </div>
        </Layout.Header>
        <Layout.Content>
          <div key={location.state?.assistantReceipt ? location.key : 'page'} className="ffContent">
            <PendingCommandsBar />
            {children}
          </div>
          <div className="ffFoot">
            {t('app.tagline')}
          </div>
        </Layout.Content>
      </Layout>
    </Layout>
  );
}
