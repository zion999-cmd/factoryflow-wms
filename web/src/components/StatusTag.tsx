import { Tag } from 'antd';

const COLOURS: Record<string, string> = {
  posted: 'green', closed: 'green', completed: 'green', shipped: 'green', approved: 'green',
  confirmed: 'blue', staged: 'blue', allocated: 'blue', in_progress: 'blue', picking: 'blue',
  reserved: 'geekblue', partially_posted: 'gold', partially_allocated: 'gold',
  pending: 'gold', requested: 'gold', paused: 'orange', exception: 'orange',
  counting: 'blue', superseded: 'default',
  variance_pending: 'orange', partially_received: 'orange', partially_confirmed: 'orange',
  cancelled: 'default', abandoned: 'red', rejected: 'red', resolved: 'green',
  verified: 'gold', consumed: 'purple', revoked: 'red', expired: 'red', LOST: 'red',
  PENDING_TRANSIT: 'gold',
};

/**
 * The business name of a state. The database keeps stable identifiers; a warehouse operator reads
 * Chinese. Anything unmapped falls back to the identifier rather than to a wrong translation.
 */
const LABELS: Record<string, string> = {
  // documents and tasks
  draft: '草稿', planned: '已计划', created: '已创建', assigned: '已分派', rejected: '已驳回',
  dispatched: '已下发', scheduled: '已排程', receiving: '收货中', received: '已收货',
  in_progress: '进行中', paused: '已暂停', exception: '异常', confirmed: '已确认',
  posted: '已过账', closed: '已关闭', cancelled: '已取消', abandoned: '已作废',
  completed: '已完成', partially_received: '部分收货', partially_confirmed: '部分确认',
  partially_posted: '部分过账', partially_allocated: '部分分配', partially_shipped: '部分发运',
  short: '短量', short_picked: '短拣',
  // outbound
  allocated: '已分配', reserved: '已预占', picking: '拣货中', picked: '已拣货',
  bound: '已绑定', fulfilled: '已履约', released: '已释放',
  staged: '已暂存', shipped: '已发运', shipped_partial: '部分发运',
  // approval
  requested: '待审批', approved: '已批准', revoked: '已撤销', consumed: '已核销',
  expired: '已过期', pending: '待处理',
  // counting / stock
  counted: '已实盘', reviewed: '已复核', variance_pending: '差异待处理',
  counting: '盘点中', superseded: '已替代',
  adjusted: '已调整', verified: '已核实', resolved: '已处理',
  // quality and stock states
  AVAILABLE: '可用', QUARANTINE: '待检', BLOCKED: '冻结', SCRAP: '报废',
  HOLD: '保留', ON_HOLD: '冻结',
  // transport
  PENDING_TRANSIT: '在途', LOST: '丢失', ARRIVED: '已到达', DEPARTED: '已发出',
  // container / equipment
  empty: '空箱', loading: '装载中', loaded: '已装载', sealed: '已封箱', open: '已开箱',
  active: '启用', inactive: '停用', disabled: '已停用', retired: '已退役',
};

const TASK_KINDS: Record<string, string> = {
  production: '生产备料', putaway: '上架', pick: '拣货', move: '移库', transfer: '调拨', replenishment: '补货',
  count: '盘点', replenish: '补货', relocation: '移库', vas: '增值作业', removal: '搬移', repack: '换装',
};

/** The business name for a task kind; unmapped kinds fall back to the identifier. */
export function kindLabel(kind?: string | null): string {
  if (!kind) return '—';
  return TASK_KINDS[kind] ?? kind;
}

/** The business name for a state identifier, for use in tables, filters and summaries. */
export function stateLabel(state?: string | null): string {
  if (!state) return '—';
  return LABELS[state] ?? state;
}

const OPEN = {inbound:'待收货',outbound:'待分配',variance:'待处理',line:'待收货'};
type OpenSubject = keyof typeof OPEN;
export function documentLabel(state:string,subject:OpenSubject) {
  return state==='open'? OPEN[subject] : stateLabel(state);
}

/** One place decides how a business state looks; screens never invent their own colours. */
export function StatusTag({ state, subject }: { state?: string | null; subject?:OpenSubject }) {
  if (!state) return <Tag>—</Tag>;
  return <Tag color={COLOURS[state] ?? 'default'}>{subject ? documentLabel(state,subject) : stateLabel(state)}</Tag>;
}
