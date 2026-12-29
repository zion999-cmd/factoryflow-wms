/**
 * One navigation model for the whole product.
 *
 * Every entry is a working screen: nothing is listed "for later", so an operator never clicks a
 * menu item that only explains its own absence. Permissions here only decide *visibility* - the
 * server decides access.
 */
import { t } from '../i18n';

export interface NavItem {
  key: string;
  path: string;
  label: string;
  permission?: string;
  /** extra permissions that also make the entry visible (any of them) */
  anyPermission?: string[];
  group: 'overview' | 'configuration' | 'operations' | 'platform' | 'intelligence';
}

export const NAV_ITEMS: NavItem[] = [
  { key: 'dashboard', path: '/', label: t('nav.dashboard'), group: 'overview' },
  { key: 'alerts', path: '/alerts', label: '预警中心', permission: 'alert.read', group: 'overview' },
  { key: 'configuration', path: '/config', label: '配置中心', permission: 'masterdata.read', group: 'configuration' },
  { key: 'masterdata', path: '/masterdata', label: t('nav.masterdata'),
    permission: 'masterdata.read', group: 'configuration' },
  { key: 'designer', path: '/designer', label: t('nav.designer'),
    permission: 'designer.read', group: 'configuration' },
  { key: 'definitions', path: '/config/definitions', label: t('nav.definitions'),
    permission: 'masterdata.read', group: 'configuration' },
  { key: 'quality-rules', path: '/config/quality', label: '质量转换规则',
    permission: 'return.quality', group: 'configuration' },
  { key: 'partners', path: '/config/partners', label: t('nav.partners'),
    permission: 'masterdata.read', group: 'configuration' },
  { key: 'onboarding', path: '/config/onboarding', label: t('nav.onboarding'),
    permission: 'masterdata.read', group: 'configuration' },
  { key: 'inbound', path: '/inbound', label: t('nav.inbound'),
    permission: 'inbound.read', group: 'operations' },
  { key: 'putaway', path: '/inbound/putaway', label: t('nav.putaway'),
    permission: 'task.read', group: 'operations' },
  { key: 'inspection', path: '/inbound/inspection', label: t('nav.inspection'), permission: 'stock.read', group: 'operations' },
  { key: 'incidents', path: '/incidents', label: t('nav.incidents'), permission: 'incident.read', group: 'operations' },
  { key: 'inventory', path: '/inventory', label: t('nav.inventory'),
    permission: 'stock.read', group: 'operations' },
  { key: 'outbound', path: '/outbound', label: t('nav.outbound'),
    permission: 'outbound.read', group: 'operations' },
  { key: 'production', path: '/production', label: t('nav.production'),
    permission: 'production.read', group: 'operations' },
  { key: 'tasks', path: '/tasks', label: t('nav.tasks'),
    permission: 'task.read', group: 'operations' },
  { key: 'operations', path: '/operations', label: t('nav.operations'),
    permission: 'task.read', group: 'operations' },
  { key: 'counting', path: '/counting', label: t('nav.counting'),
    permission: 'count.read', anyPermission: ['count.execute'], group: 'operations' },
  { key: 'reverse', path: '/reverse', label: t('nav.reverse'),
    permission: 'return.read', group: 'operations' },
  { key: 'strategy', path: '/strategy', label: t('nav.strategy'),
    permission: 'stock.read', group: 'intelligence' },
  { key: 'reports', path: '/reports', label: t('nav.reports'),
    permission: 'stock.read', anyPermission: ['inbound.read', 'outbound.read', 'task.read', 'production.read',
      'count.read', 'approval.read', 'return.read', 'designer.read'], group: 'intelligence' },
  { key: 'approvals', path: '/approvals', label: t('nav.approvals'),
    group: 'platform' },
  { key: 'integration', path: '/integration', label: '集成中心', permission: 'integration.read', group: 'platform' },
  { key: 'admin', path: '/admin', label: t('nav.admin'),
    permission: 'admin.identity', anyPermission: ['admin.authorize'], group: 'platform' },
];

export const NAV_GROUPS: { key: NavItem['group']; label: string }[] = [
  { key: 'overview', label: '概览' },
  { key: 'configuration', label: '基础配置' },
  { key: 'operations', label: '仓储作业' },
  { key: 'platform', label: '平台' },
  { key: 'intelligence', label: '分析与智能' },
];
