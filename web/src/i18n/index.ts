/** Chinese is the product default; the dictionary is the single place new locales plug in. */
export type Locale = 'zh-CN';

export const DEFAULT_LOCALE: Locale = 'zh-CN';

const zh = {
  'app.name': 'FactoryFlow WMS',
  'app.tagline': '标准仓储执行系统',
  'nav.dashboard': '运营工作台',
  'nav.masterdata': '主数据',
  'nav.designer': '仓库设计器',
  'nav.definitions': '标准定义',
  'nav.partners': '业务伙伴',
  'nav.onboarding': '初始化向导',
  'nav.inbound': '入库管理',
  'nav.production': '生产物流',
  'nav.incidents': '库存异常',
  'nav.inventory': '库存管理',
  'nav.outbound': '出库管理',
  'nav.putaway': '上架作业',
  'nav.inspection': '待检与处置',
  'nav.operations': '库内作业',
  'nav.counting': '盘点管理',
  'nav.reverse': '逆向物流',
  'nav.tasks': '任务中心',
  'nav.strategy': '策略与优化',
  'nav.approvals': '审批中心',
  'nav.reports': '报表与追溯',
  'nav.admin': '系统管理',
  'scope.warehouse': '仓库',
  'scope.owner': '货主',
  'scope.all': '全部',
  'scope.switched': '已切换业务作用域',
  'auth.login': '登录',
  'auth.logout': '退出登录',
  'auth.code': '账号',
  'auth.password': '密码',
  'auth.changePassword': '修改密码',
  'common.search': '搜索',
  'common.refresh': '刷新',
  'common.create': '新建',
  'common.save': '保存',
  'common.cancel': '取消',
  'common.empty': '暂无数据',
  'common.loading': '加载中…',
  'common.detail': '详情',
  'common.actions': '操作',
  'common.total': '共 {count} 条',
};

const dictionaries: Record<Locale, Record<string, string>> = { 'zh-CN': zh };

export function t(key: string, params?: Record<string, string | number>): string {
  const template = dictionaries[DEFAULT_LOCALE][key] ?? key;
  if (!params) return template;
  return Object.entries(params).reduce(
    (text, [name, value]) => text.replaceAll(`{${name}}`, String(value)),
    template,
  );
}
