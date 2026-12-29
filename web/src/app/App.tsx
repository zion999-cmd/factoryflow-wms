import { Assistant } from '../copilot/Assistant';
import { FieldApp } from '../field/FieldApp';
import { Button, ConfigProvider, Result } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import { BrowserRouter, Link, Route, Routes } from 'react-router-dom';
import { useSession } from './session-context';
import { LoginPage } from '../auth/LoginPage';
import { AppLayout } from '../layout/AppLayout';
import { IntegrationPage } from '../pages/integration/IntegrationPage';
import { AlertsPage } from '../pages/dashboard/AlertsPage';
import { DashboardPage } from '../pages/dashboard/DashboardPage';
import { MasterDataPage } from '../pages/masterdata/MasterDataPage';
import { AdminPage } from '../pages/admin/AdminPage';
import { PasswordPage } from '../pages/account/PasswordPage';
import { ApprovalListPage } from '../pages/approvals/ApprovalListPage';
import { ApprovalExecutePage } from '../pages/approvals/ApprovalExecutePage';
import { DefinitionsPage } from '../pages/config/DefinitionsPage';
import { Designer as FlowDesigner } from '../pages/config/flows/Designer';
import { QualityRules } from '../pages/config/QualityRules';
import { ConfigurationCenter } from '../pages/config/ConfigurationCenter';
import { OnboardingPage } from '../pages/config/OnboardingPage';
import { PartnersPage } from '../pages/config/PartnersPage';
import { DesignerPage } from '../pages/designer/DesignerPage';
import { InboundPage } from '../pages/inbound/InboundPage';
import { PutawayPage } from '../pages/inbound/PutawayPage';
import { InspectionPage } from '../pages/inbound/InspectionPage';
import { ProductionPage } from '../pages/production/ProductionPage';
import { IncidentsPage } from '../pages/inventory/IncidentsPage';
import { InventoryPage } from '../pages/inventory/InventoryPage';
import { OutboundPage } from '../pages/outbound/OutboundPage';
import { OperationsPage } from '../pages/operations/OperationsPage';
import { CountingPage } from '../pages/counting/CountingPage';
import { ReversePage } from '../pages/reverse/ReversePage';
import { TaskCenterPage } from '../pages/tasks/TaskCenterPage';
import { StrategyPage } from '../pages/strategy/StrategyPage';
import { ReportsPage } from '../pages/reports/ReportsPage';

/** A stale link must explain itself instead of rendering a half console. */
function RequireSession({ children }: { children: React.ReactNode }) {
  return <>{children}</>;
}

export function App() {
  const { session, restoring, signOut } = useSession();
  const awaitingScope = session && !session.global_scope && !session.warehouse_ids.length &&
    !session.owner_ids.length && !session.permissions.some(p => ['admin.identity','admin.authorize'].includes(p));

  return (
    <ConfigProvider locale={zhCN} theme={{
      token:{colorPrimary:'#096b62',colorInfo:'#18618c',colorLink:'#126893',colorText:'#172e3a',
        colorTextSecondary:'#506676',colorBorder:'#cbd6dd',colorBorderSecondary:'#e0e8ed',
        colorBgLayout:'#f2f5f7',colorError:'#b52c31',borderRadius:5,fontSize:14,
        fontFamily:'-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif'},
      components:{
        Table:{headerBg:'#f2f6f8',headerColor:'#355062',rowHoverBg:'#ecf7f5',cellPaddingBlockSM:10},
        Button:{primaryShadow:'none',defaultShadow:'none'},
        Menu:{darkItemBg:'#152e3b',darkItemSelectedBg:'#145d5c',darkItemHoverBg:'#223f4e',darkItemColor:'#d4dfe4',itemHeight:36},
        Card:{headerFontSizeSM:15},Tabs:{horizontalItemGutter:22},
      },
    }}>
      {restoring ? (
        <Result status="info" title="正在恢复会话…" subTitle="正在校验已保存的登录凭证。" />
      ) : !session ? (
        <LoginPage />
      ) : awaitingScope ? (
        <BrowserRouter basename="/app">
          <Routes>
            <Route path="/account/password" element={<><Link to="/">返回账号状态</Link><PasswordPage /></>} />
            <Route path="*" element={
              <Result status="info" title="账号已登录，等待分配业务范围"
                subTitle={`${session.principal_id} 尚无可用的仓库和货主。请联系管理员核对岗位及数据范围，授权后刷新或重新登录。`}
                extra={[
                  <Button type="primary" key="reload" onClick={() => window.location.reload()}>刷新授权</Button>,
                  <Link key="password" to="/account/password">修改密码</Link>,
                  <Button key="logout" onClick={() => void signOut()}>退出登录</Button>,
                ]} />
            } />
          </Routes>
        </BrowserRouter>
      ) : (
        <BrowserRouter basename="/app">
          <Routes><Route path="/pda/*" element={<FieldApp/>}/><Route path="*" element={<AppLayout>
            <Routes>
              <Route path="/" element={<DashboardPage />} />
              <Route path="/integration" element={<IntegrationPage />} />
              <Route path="/alerts" element={<AlertsPage />} />
              <Route path="/masterdata" element={<MasterDataPage />} />
              <Route path="/approvals" element={<ApprovalListPage />} />
              <Route path="/approvals/execute" element={<ApprovalExecutePage />} />
              <Route path="/approvals/:approvalId" element={<ApprovalListPage />} />
              <Route path="/admin" element={<AdminPage />} />
              <Route path="/account/password" element={<PasswordPage />} />
              <Route path="/designer" element={<DesignerPage />} />
              <Route path="/config/definitions" element={<DefinitionsPage />} />
              <Route path="/config/flows" element={<FlowDesigner />} />
              <Route path="/config/quality" element={<QualityRules />} />
              <Route path="/config/partners" element={<PartnersPage />} />
              <Route path="/config" element={<ConfigurationCenter />} />
              <Route path="/config/onboarding" element={<OnboardingPage />} />
              <Route path="/inbound" element={<InboundPage />} />
              <Route path="/inbound/putaway" element={<PutawayPage />} />
              <Route path="/inbound/inspection" element={<InspectionPage />} />
              <Route path="/production" element={<ProductionPage />} />
              <Route path="/incidents" element={<IncidentsPage />} />
              <Route path="/inventory" element={<InventoryPage />} />
              <Route path="/outbound" element={<OutboundPage />} />
              <Route path="/tasks" element={<TaskCenterPage />} />
              <Route path="/operations" element={<OperationsPage />} />
              <Route path="/counting" element={<CountingPage />} />
              <Route path="/reverse" element={<ReversePage />} />
              <Route path="/strategy" element={<StrategyPage />} />
              <Route path="/reports" element={<ReportsPage />} />
              <Route path="*" element={
                <RequireSession>
                  <Result status="404" title="页面不存在" extra={<Link to="/">返回工作台</Link>} />
                </RequireSession>
              } />
            </Routes>
          </AppLayout>}/></Routes>
          <Assistant key={session.session_id}/>
        </BrowserRouter>
      )}
    </ConfigProvider>
  );
}
