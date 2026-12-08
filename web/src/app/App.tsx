import { ConfigProvider, Result } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import { BrowserRouter, Link, Route, Routes } from 'react-router-dom';
import { useSession } from './session-context';
import { LoginPage } from '../auth/LoginPage';
import { AppLayout } from '../layout/AppLayout';
import { DashboardPage } from '../pages/dashboard/DashboardPage';
import { MasterDataPage } from '../pages/masterdata/MasterDataPage';
import { AdminPage } from '../pages/admin/AdminPage';
import { PasswordPage } from '../pages/account/PasswordPage';
import { ApprovalListPage } from '../pages/approvals/ApprovalListPage';
import { ApprovalExecutePage } from '../pages/approvals/ApprovalExecutePage';
import { CopilotPanel } from '../pages/copilot/CopilotPanel';
import { NotDelivered } from '../components/NotDelivered';
import { DesignerPage } from '../pages/designer/DesignerPage';

/** A stale link must explain itself instead of rendering a half console. */
function RequireSession({ children }: { children: React.ReactNode }) {
  return <>{children}</>;
}

export function App() {
  const { session, restoring } = useSession();

  return (
    <ConfigProvider locale={zhCN} theme={{ token: { colorPrimary: '#1677ff', borderRadius: 6 } }}>
      {restoring ? (
        <Result status="info" title="正在恢复会话…" subTitle="用服务端校验已保存的凭证。" />
      ) : !session ? (
        <LoginPage />
      ) : (
        <BrowserRouter basename="/app">
          <AppLayout>
            <Routes>
              <Route path="/" element={<DashboardPage />} />
              <Route path="/masterdata" element={<MasterDataPage />} />
              <Route path="/approvals" element={<ApprovalListPage />} />
              <Route path="/approvals/execute" element={<ApprovalExecutePage />} />
              <Route path="/approvals/:approvalId" element={<ApprovalListPage />} />
              <Route path="/admin" element={<AdminPage />} />
              <Route path="/account/password" element={<PasswordPage />} />
              <Route path="/copilot" element={<CopilotPanel />} />
              <Route path="/designer" element={<DesignerPage />} />
              <Route path="/inbound" element={<NotDelivered module="入库管理" stage="P0006.3" />} />
              <Route path="/inventory" element={<NotDelivered module="库存管理" stage="P0006.3" />} />
              <Route path="/outbound" element={<NotDelivered module="出库管理" stage="P0006.3" />} />
              <Route path="/tasks" element={<NotDelivered module="任务中心" stage="P0006.3" />} />
              <Route path="/operations" element={<NotDelivered module="库内作业" stage="P0006.3" />} />
              <Route path="/counting" element={<NotDelivered module="盘点管理" stage="P0006.3" />} />
              <Route path="/reverse" element={<NotDelivered module="逆向物流" stage="P0006.3" />} />
              <Route path="/strategy" element={<NotDelivered module="策略与优化" stage="P0006.3" />} />
              <Route path="/reports" element={<NotDelivered module="报表与追溯" stage="P0006.3" />} />
              <Route path="*" element={
                <RequireSession>
                  <Result status="404" title="页面不存在" extra={<Link to="/">返回工作台</Link>} />
                </RequireSession>
              } />
            </Routes>
          </AppLayout>
        </BrowserRouter>
      )}
    </ConfigProvider>
  );
}
