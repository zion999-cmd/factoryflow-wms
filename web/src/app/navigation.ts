/**
 * One navigation model for the whole product.
 *
 * A module appears in the sidebar when it is either delivered (`stage: 'P0006.1'`) or planned
 * for a specific later stage; planned modules route to an explicit "not delivered" screen so
 * nobody mistakes them for working features. Permissions here only decide *visibility* -
 * the server decides access.
 */
import { t } from '../i18n';

export type ModuleStage = 'P0006.1' | 'P0006.2' | 'P0006.3' | 'P0006.4' | 'P0006.5';

export interface NavItem {
  key: string;
  path: string;
  label: string;
  stage: ModuleStage;
  permission?: string;
  group: 'overview' | 'masterdata' | 'operations' | 'platform' | 'intelligence';
}

export const NAV_ITEMS: NavItem[] = [
  { key: 'dashboard', path: '/', label: t('nav.dashboard'), stage: 'P0006.1', group: 'overview' },
  { key: 'masterdata', path: '/masterdata', label: t('nav.masterdata'), stage: 'P0006.1',
    permission: 'masterdata.write', group: 'masterdata' },
  { key: 'designer', path: '/designer', label: t('nav.designer'), stage: 'P0006.2',
    permission: 'designer.read', group: 'masterdata' },
  { key: 'inbound', path: '/inbound', label: t('nav.inbound'), stage: 'P0006.3',
    permission: 'inbound.read', group: 'operations' },
  { key: 'putaway', path: '/inbound/putaway', label: t('nav.putaway'), stage: 'P0006.3',
    permission: 'task.read', group: 'operations' },
  { key: 'inspection', path: '/inbound/inspection', label: t('nav.inspection'),
    stage: 'P0006.3', permission: 'stock.read', group: 'operations' },
  { key: 'inventory', path: '/inventory', label: t('nav.inventory'), stage: 'P0006.3',
    permission: 'stock.read', group: 'operations' },
  { key: 'outbound', path: '/outbound', label: t('nav.outbound'), stage: 'P0006.3',
    permission: 'outbound.read', group: 'operations' },
  { key: 'tasks', path: '/tasks', label: t('nav.tasks'), stage: 'P0006.3',
    permission: 'task.read', group: 'operations' },
  { key: 'operations', path: '/operations', label: t('nav.operations'), stage: 'P0006.3',
    permission: 'task.read', group: 'operations' },
  { key: 'counting', path: '/counting', label: t('nav.counting'), stage: 'P0006.3',
    permission: 'count.read', group: 'operations' },
  { key: 'reverse', path: '/reverse', label: t('nav.reverse'), stage: 'P0006.3',
    permission: 'return.read', group: 'operations' },
  { key: 'strategy', path: '/strategy', label: t('nav.strategy'), stage: 'P0006.3',
    permission: 'stock.read', group: 'intelligence' },
  { key: 'reports', path: '/reports', label: t('nav.reports'), stage: 'P0006.3',
    permission: 'stock.read', group: 'intelligence' },
  { key: 'approvals', path: '/approvals', label: t('nav.approvals'), stage: 'P0006.1',
    group: 'platform' },
  { key: 'admin', path: '/admin', label: t('nav.admin'), stage: 'P0006.1',
    permission: 'admin.identity', group: 'platform' },
  { key: 'copilot', path: '/copilot', label: t('nav.copilot'), stage: 'P0006.5',
    group: 'intelligence' },
];

export const NAV_GROUPS: { key: NavItem['group']; label: string }[] = [
  { key: 'overview', label: '概览' },
  { key: 'masterdata', label: '主数据与设计' },
  { key: 'operations', label: '仓储作业' },
  { key: 'platform', label: '平台' },
  { key: 'intelligence', label: '分析与智能' },
];

/** Stages whose modules are actually delivered (the sidebar labels the rest). */
export const DELIVERED_STAGES: ModuleStage[] = ['P0006.1', 'P0006.2', 'P0006.3'];
