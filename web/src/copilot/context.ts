/**
 * The business context a copilot needs, defined before any model exists.
 *
 * P0006.5 will attach a real runtime; this stage fixes the *contract* so the Web console and
 * (later) PDA and the copilot share one description of "what the user is doing". The model
 * never receives credentials: only a bounded description plus the ability to ask the server
 * for capabilities the current user may call.
 */
export interface CopilotContext {
  /** which page the user is on (a route key from navigation.ts) */
  module: string;
  /** the object the page is about, when it has one */
  subject?: {
    kind: 'product' | 'owner' | 'warehouse' | 'task' | 'receipt' | 'order' | 'approval';
    id: string | number;
    label: string;
  };
  /** verified scope, copied from /v1/auth/me - never invented */
  scope: { warehouseId: number | null; ownerId: number | null };
  /** what this user may call (server-derived, used to bound suggestions) */
  capabilityIds: string[];
}

export type CopilotSuggestionKind = 'answer' | 'proposal' | 'action';

export interface CopilotSuggestion {
  kind: CopilotSuggestionKind;
  text: string;
  /** a proposal never executes itself; it becomes an approval request */
  requiresApproval?: boolean;
  capabilityId?: string;
}

/** Stage marker: the UI must say what is real and what is not yet available. */
export const COPILOT_RUNTIME_STATUS = {
  runtime: 'not_enabled' as const,
  reason: 'P0006.5 才接入真实模型服务；本阶段只交付交互架构与上下文契约。',
  canQuery: true,
  canPropose: false,
  canExecute: false,
};
