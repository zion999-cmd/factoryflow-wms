/**
 * One business submission, one command reference (P0006.1 §2).
 *
 * Rules this module enforces:
 * - a **write** keeps the same `command_ref` for its whole lifecycle, so a retry after an
 *   unknown outcome cannot create a second business fact;
 * - a second click while one submission is in flight is ignored, not turned into a new command;
 * - when the outcome is unknown (network loss, 5xx) the reference stays *pending* and the UI asks
 *   `/v1/commands/{ref}` before anything else;
 * - a definitive refusal (400/409/422) clears the pending entry - it is answered, not unknown;
 * - the pending list is **per principal and per exact payload**, so the next user on the same
 *   browser cannot resume somebody else's write, and two submissions never merge;
 * - reads never register anything: `readCapability` goes through `invokeRead`.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ApiError, describeError } from './errors';
import {
  canonicalPayload, forgetPending, forgetSubmission, invoke, invokeRead, newCommandRef,
  pendingCommands, pendingRefFor, queryCommand, rememberPending,
} from './commands';
import { useSession } from '../app/session-context';

const PENDING_EVENT = 'ffwms:pending-changed';

/** Tell the shell to re-read the pending list and to refresh data after a settlement. */
function announce(settled = false): void {
  window.dispatchEvent(new Event(PENDING_EVENT));
  if (settled) window.dispatchEvent(new Event('ffwms:reload'));
}

export function onPendingChanged(handler: () => void): () => void {
  window.addEventListener(PENDING_EVENT, handler);
  return () => window.removeEventListener(PENDING_EVENT, handler);
}

export type SubmissionState = 'idle' | 'sending' | 'unknown' | 'done' | 'refused';

export interface SubmissionRecord {
  commandRef: string;
  capabilityId: string;
  state: SubmissionState;
  result?: unknown;
  message?: string;
}

/**
 * What a caller may safely tell the operator after a submission.
 *
 * `unknown` is deliberately distinct from `done`: the screen must not claim success, close the
 * form or reload as if the write had landed.
 */
export type SubmissionOutcome =
  | { kind: 'done'; record: SubmissionRecord }
  | { kind: 'unknown'; record: SubmissionRecord }
  | { kind: 'duplicate'; record: SubmissionRecord }
  | { kind: 'refused'; record: SubmissionRecord; error: unknown };

/** The result of asking the server about one reference, in the operator's language. */
export type Settlement =
  | { kind: 'executed'; commandRef: string; result: unknown }
  | { kind: 'not_found'; commandRef: string }
  | { kind: 'denied'; commandRef: string; error: ApiError }
  | { kind: 'failed'; commandRef: string; error: unknown };

export function describeSettlement(settlement: Settlement): string {
  switch (settlement.kind) {
    case 'executed':
      return '该操作已由系统完成：结果已恢复，刷新页面即可看到最新数据。';
    case 'not_found':
      // 404 is "this query found nothing", not proof that the request never ran: it may still
      // be in flight. The reference is kept so a retry stays idempotent.
      return '暂未查到该操作：请求可能还在途中。稍后用同一次提交重试是安全的，不会重复执行。';
    case 'denied':
      return settlement.error.status === 401
        ? '查询被拒绝：会话已失效，请重新登录后再次查询。'
        : '查询被拒绝：当前账号无权查看该操作结果，提交状态仍未确认。';
    case 'failed':
      return `查询失败（${describeError(settlement.error)}）：提交状态仍未确认，请稍后重试。`;
  }
}

export interface UseSubmission {
  run: (capabilityId: string, payload: Record<string, unknown>,
        options?: { approvalToken?: string; commandRef?: string }) => Promise<SubmissionRecord>;
  /** A write, reported as an outcome a page can branch on without guessing. */
  write: (capabilityId: string, payload: Record<string, unknown>,
          options?: { approvalToken?: string; commandRef?: string }) => Promise<SubmissionOutcome>;
  busy: boolean;
  last: SubmissionRecord | null;
  /** Ask the server about an unknown reference; settles and clears it when executed. */
  reconcile: (commandRef: string) => Promise<Settlement>;
  pending: string[];
}

export function useSubmission(): UseSubmission {
  const { token, session } = useSession();
  const [busy, setBusy] = useState(false);
  const [last, setLast] = useState<SubmissionRecord | null>(null);
  const inFlight = useRef<Map<string, string>>(new Map());
  const principal = session?.principal_id ?? 'anonymous';

  const [pending, setPending] = useState<string[]>(() =>
    pendingCommands(principal).map((row) => row.commandRef));

  const refreshPending = useCallback(() => {
    setPending(pendingCommands(principal).map((row) => row.commandRef));
  }, [principal]);

  useEffect(() => {
    refreshPending();
    return onPendingChanged(refreshPending);
  }, [refreshPending, token]);

  const reconcile = useCallback(async (commandRef: string): Promise<Settlement> => {
    const query = await queryCommand(token, commandRef);
    if (query.state === 'executed') {
      // Settled: clear this reference *and* any other unresolved attempt for the same
      // submission, then let the pages refresh their real facts.
      const settled = pendingCommands(principal).find((row) => row.commandRef === commandRef);
      forgetPending(commandRef);
      if (settled) {
        forgetSubmission(settled.principal, settled.capabilityId,
          JSON.parse(settled.payload) as Record<string, unknown>);
      }
      setLast({ commandRef, capabilityId: query.lookup.capability_id, state: 'done',
                result: query.lookup.result, message: '系统已完成该操作（结果已恢复）' });
      refreshPending();
      announce(true);
      return { kind: 'executed', commandRef, result: query.lookup.result };
    }
    if (query.state === 'denied') {
      // The reference stays pending: a permission problem is not an answer about the write.
      setLast({ commandRef, capabilityId: '', state: 'unknown',
                message: describeSettlement({ kind: 'denied', commandRef, error: query.error }) });
      return { kind: 'denied', commandRef, error: query.error };
    }
    if (query.state === 'not_found') {
      setLast({ commandRef, capabilityId: '', state: 'unknown',
                message: describeSettlement({ kind: 'not_found', commandRef }) });
      return { kind: 'not_found', commandRef };
    }
    setLast({ commandRef, capabilityId: '', state: 'unknown',
              message: describeSettlement({ kind: 'failed', commandRef, error: query.error }) });
    return { kind: 'failed', commandRef, error: query.error };
  }, [token, principal, refreshPending]);

  const run = useCallback(async (
    capabilityId: string,
    payload: Record<string, unknown>,
    options: { approvalToken?: string; commandRef?: string } = {},
  ): Promise<SubmissionRecord> => {
    if (!token) throw new ApiError('会话已失效', { kind: 'auth', status: 401 });
    const key = `${capabilityId}:${canonicalPayload(payload)}`;
    const existing = inFlight.current.get(key);
    if (existing) {
      // Same submission already on the wire: reuse its reference instead of doubling the write.
      return { commandRef: existing, capabilityId, state: 'sending' };
    }
    // A legal retry reuses the reference of the unanswered attempt for the same submission,
    // so the server replays its original result instead of creating a second business fact.
    const earlierRef = pendingRefFor(principal, capabilityId, payload);
    const commandRef = earlierRef ?? options.commandRef ?? newCommandRef('web');
    inFlight.current.set(key, commandRef);
    setBusy(true);
    try {
      if (earlierRef) {
        // Never re-send a write before asking what happened to the earlier attempt: the server may
        // already have executed it. Only "not found" makes a send safe, and it must reuse the ref.
        const settlement = await reconcile(earlierRef);
        if (settlement.kind === 'executed') {
          // Recovered: the business fact exists. Report it; the operator sees the real result and
          // no second write leaves the browser.
          const recovered: SubmissionRecord = {
            commandRef: earlierRef, capabilityId, state: 'done', result: settlement.result,
            message: '系统已完成该提交（结果已恢复）',
          };
          setLast(recovered);
          return recovered;
        }
        if (settlement.kind !== 'not_found') {
          // Denied or the query itself failed: the outcome is still unknown, so keep the form and
          // the reference rather than firing a second, possibly duplicate, write.
          const blocked: SubmissionRecord = {
            commandRef: earlierRef, capabilityId, state: 'unknown',
            message: describeSettlement(settlement),
          };
          setLast(blocked);
          return blocked;
        }
        // Not found: safe to retry below, with the original reference.
      }
      rememberPending({
        commandRef,
        capabilityId,
        principal,
        payload: canonicalPayload(payload),
        createdAt: new Date().toISOString(),
      });
      refreshPending();
      try {
        const response = await invoke(token, capabilityId, payload, {
          commandRef,
          approvalToken: options.approvalToken,
          principal,
        });
        // The server answered: nothing about this submission is unknown any more.
        forgetSubmission(principal, capabilityId, payload);
        refreshPending();
        announce();
        const record: SubmissionRecord = {
          commandRef, capabilityId, state: 'done', result: response.result,
        };
        setLast(record);
        return record;
      } catch (error) {
        const unknown = !(error instanceof ApiError) || error.kind === 'network'
          || error.kind === 'server';
        if (unknown) {
          refreshPending();
          // Tell the shell: the pending bar owns "we do not know", so it must appear now rather
          // than after the next navigation.
          announce();
          const record: SubmissionRecord = {
            commandRef, capabilityId, state: 'unknown',
            message: '结果未确认：已保留本次提交，请先查询再决定是否重试。',
          };
          setLast(record);
          return record;
        }
        // A definitive answer: the server refused it, so nothing is pending any more.
        forgetPending(commandRef);
        refreshPending();
        announce();
        if (error instanceof ApiError && error.kind === 'auth') {
          setLast({ commandRef, capabilityId, state: 'refused',
                    message: '会话已失效，请重新登录' });
        } else {
          setLast({ commandRef, capabilityId, state: 'refused',
                    message: describeError(error) });
        }
        throw error;
      }
    } finally {
      inFlight.current.delete(key);
      setBusy(inFlight.current.size > 0);
    }
  }, [token, principal, refreshPending, reconcile]);

  const write = useCallback(async (
    capabilityId: string,
    payload: Record<string, unknown>,
    options: { approvalToken?: string; commandRef?: string } = {},
  ): Promise<SubmissionOutcome> => {
    try {
      const record = await run(capabilityId, payload, options);
      if (record.state === 'unknown') return { kind: 'unknown', record };
      if (record.state === 'sending') return { kind: 'duplicate', record };
      return { kind: 'done', record };
    } catch (error) {
      return {
        kind: 'refused',
        record: { commandRef: '', capabilityId, state: 'refused', message: describeError(error) },
        error,
      };
    }
  }, [run]);

  return useMemo(() => ({ run, write, busy, last, reconcile, pending }),
    [run, write, busy, last, reconcile, pending]);
}

/** Read helper: reads are not commands and must not create or register a reference. */
export async function readCapability(token: string | null, capabilityId: string,
                                     payload: Record<string, unknown>) {
  return invokeRead(token, capabilityId, payload);
}

export { pendingCommands };
