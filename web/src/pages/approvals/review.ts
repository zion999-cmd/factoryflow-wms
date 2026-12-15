export interface Progress { state: string; required: boolean }

export const reviewLabels: Record<string, string> = {
  pending: '待审批', approved: '已批准，待下达', unsubmitted: '未送审', withdrawn: '已撤回',
  rejected: '已驳回', invalidated: '原申请已失效', stale: '单据或规则已变化', executed: '已执行',
};

export function canRelease(progress: Progress, eligible: boolean) {
  return !eligible || !progress.required || ['approved', 'executed'].includes(progress.state);
}
