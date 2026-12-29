import type {ApprovalSummary} from '../../api/types';

export function operation(row: Partial<ApprovalSummary>) {
  if (row.capability_id === 'CAP-RES-015') return '仓储策略发布';
  if (row.capability_id === 'CAP-OPEN-002') return '期初建账';
  if (row.capability_id === 'CAP-KIT-002') return '组拆套转换';
  if (row.capability_id === 'CAP-MV-002') return '移库或调拨补偿';
  if (row.capability_id === 'CAP-TASK-005') {
    switch (row.task_review?.action) {
      case 'mark_lost': return '登记在途丢失';
      case 'restore_loss': return '找回并恢复';
      case 'write_off_loss': return '核销在途损失';
      default: return '在途损失处理';
    }
  }
  if(row.capability_id==='CAP-IN-012')return '入库短收';
  if(row.capability_id==='CAP-RET-004')return '库存报废';
  if(row.capability_id==='CAP-CNT-009')return '盘点调整';
  return '业务审批';
}
