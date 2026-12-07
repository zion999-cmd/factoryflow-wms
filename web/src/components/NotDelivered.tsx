import { Alert, Typography } from 'antd';
import { Page } from './Page';
import { t } from '../i18n';

/** Modules planned for a later stage are labelled as such - never as working screens. */
export function NotDelivered({ module, stage }: { module: string; stage: string }) {
  return (
    <Page title={module} breadcrumb={[t('nav.dashboard'), module]}>
      <Alert
        type="info"
        showIcon
        message={`${module} —— ${t('common.notDelivered')}`}
        description={`该模块属于 ${stage} 的实施范围。本阶段（P0006.1）只交付运营工作台、主数据、系统管理与审批中心；这里不会用占位按钮或模拟数据冒充已交付功能。`}
      />
      <Typography.Paragraph type="secondary" style={{ marginTop: 16 }}>
        已建立的只是产品路由与归属，导航结构在后续阶段复用。
      </Typography.Paragraph>
    </Page>
  );
}
