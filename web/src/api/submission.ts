/**
 * One business submission, one command reference (P0006.1 §5).
 *
 * Rules this module enforces:
 * - a **write** keeps the same `command_ref` for its whole lifecycle, so a retry after an
 *   unknown outcome cannot create a second business fact;
 * - a second click while one submission is in flight is ignored, not turned into a new command;
 * - when the outcome is unknown the reference stays *pending* (scoped to the principal) and the
 *   UI asks `/v1/commands/{ref}` before anything else;
 * - a definitive refusal (400/409/422) clears the pending entry - it is answered, not unknown;
 * - only a network failure/5xx keeps it pending;
 * - the pending list is per principal, so the next user on the same browser cannot resume
 *   somebody else's write.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ApiError, describeError } from './errors';
import {
  digestPayload, invoke, lookupCommand, newCommandRef, pendingCommands, pendingRefFor,
  rememberPending, forgetPending,
} from './commands';
import { useSession } from '../app/session-context';

const PENDING_KEY = 'ffwms.pending_by_principal';
const PENDING_EVENT = 'ffwms:pending-changed';

/** Notify the shell so the "unknown outcome" bar follows the storage, not a local copy. */
function announce(): void {
  window.dispatchEvent(new Event(PENDING_EVENT));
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

function readPendingMap(): Record<string, string[]> {
  try {
    return JSON.parse(localStorage.getItem(PENDING_KEY) ?? '{}') as Record<string, string[]>;
  } catch {
    return {};
  }
}

function writePendingMap(map: Record<string, string[]>): void {
  try {
    localStorage.setItem(PENDING_KEY, JSON.stringify(map));
  } catch {
    /* storage is optional: the in-memory record still protects this tab */
  }
}

/** Remember, per principal, which references are still unknown. */
export function markPendingForPrincipal(principal: string, commandRef: string): void {
  const map = readPendingMap();
  const rows = new Set(map[principal] ?? []);
  rows.add(commandRef);
  map[principal] = [...rows];
  writePendingMap(map);
  announce();
}

export function clearPendingForPrincipal(principal: string, commandRef: string): void {
  const map = readPendingMap();
  map[principal] = (map[principal] ?? []).filter((ref) => ref !== commandRef);
  writePendingMap(map);
  announce();
}

/** Forget a reference the operator has decided to abandon (it was never answered). */
export function dropPendingForPrincipal(principal: string, commandRef: string): void {
  clearPendingForPrincipal(principal, commandRef);
}

export function pendingForPrincipal(principal: string): string[] {
  return readPendingMap()[principal] ?? [];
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

export interface UseSubmission {
  run: (capabilityId: string, payload: Record<string, unknown>,
        options?: { approvalToken?: string }) => Promise<SubmissionRecord>;
  busy: boolean;
  last: SubmissionRecord | null;
  /** re-ask the server about an unknown reference; returns true when it is settled */
  reconcile: (commandRef: string) => Promise<boolean>;
  pending: string[];
  /** A write, reported as an outcome a page can branch on without guessing. */
  write: (capabilityId: string, payload: Record<string, unknown>,
          options?: { approvalToken?: string }) => Promise<SubmissionOutcome>;
}

export function useSubmission(): UseSubmission {
  const { token, session } = useSession();
  const [busy, setBusy] = useState(false);
  const [last, setLast] = useState<SubmissionRecord | null>(null);
  const inFlight = useRef<Map<string, string>>(new Map());
  const principal = session?.principal_id ?? 'anonymous';

  // Scope switching or a lost session invalidates outstanding references: they belong to a
  // request the user can no longer see the context of.
  const [pending, setPending] = useState<string[]>(() => pendingForPrincipal(principal));

  useEffect(() => {
    setPending(pendingForPrincipal(principal));
  }, [principal, token]);

  const reconcile = useCallback(async (commandRef: string): Promise<boolean> => {
    const lookup = await lookupCommand(token, commandRef);
    if (!lookup) return false;
    clearPendingForPrincipal(principal, commandRef);
    setPending(pendingForPrincipal(principal));
    setLast({ commandRef, capabilityId: lookup.capability_id, state: 'done',
              result: lookup.result, message: '服务器已执行该命令（结果已恢复）' });
    return true;
  }, [token, principal]);

  const run = useCallback(async (
    capabilityId: string,
    payload: Record<string, unknown>,
    options: { approvalToken?: string } = {},
  ): Promise<SubmissionRecord> => {
    if (!token) throw new ApiError('会话已失效', { kind: 'auth', status: 401 });
    const key = `${capabilityId}:${JSON.stringify(payload)}`;
    const existing = inFlight.current.get(key);
    if (existing) {
      // Same submission already on the wire: reuse its reference instead of doubling the write.
      return { commandRef: existing, capabilityId, state: 'sending' };
    }
    // A legal retry reuses the reference of the unanswered attempt for the same submission,
    // so the server replays its original result instead of creating a second business fact.
    const commandRef = pendingRefFor(capabilityId, payload) ?? newCommandRef('web');
    inFlight.current.set(key, commandRef);
    setBusy(true);
    rememberPending({
      commandRef,
      capabilityId,
      createdAt: new Date().toISOString(),
      payloadDigest: digestPayload(payload),
    });
    try {
      const response = await invoke(token, capabilityId, payload, {
        commandRef,
        approvalToken: options.approvalToken,
      });
      forgetPending(commandRef);
      const record: SubmissionRecord = {
        commandRef, capabilityId, state: 'done', result: response.result,
      };
      setLast(record);
      return record;
    } catch (error) {
      if (error instanceof ApiError && error.outcomeUnknown) {
        markPendingForPrincipal(principal, commandRef);
        setPending(pendingForPrincipal(principal));
        const record: SubmissionRecord = {
          commandRef, capabilityId, state: 'unknown',
          message: '结果未知：已保留命令引用，先查询再决定是否重试。',
        };
        setLast(record);
        return record;
      }
      // A definitive answer: the server refused it, so nothing is pending any more.
      forgetPending(commandRef);
      if (error instanceof ApiError && error.kind === 'auth') {
        // Session expired: the shell signs out; the message is already user-facing.
        setLast({ commandRef, capabilityId, state: 'refused',
                  message: '会话已失效，请重新登录' });
      } else {
        setLast({ commandRef, capabilityId, state: 'refused',
                  message: describeError(error) });
      }
      throw error;
    } finally {
      inFlight.current.delete(key);
      setBusy(false);
    }
  }, [token, principal]);

  const write = useCallback(async (
    capabilityId: string,
    payload: Record<string, unknown>,
    options: { approvalToken?: string } = {},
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

/** Read helper: reads are not commands and must not create a reference. */
export async function readCapability(token: string | null, capabilityId: string,
                                     payload: Record<string, unknown>) {
  const { callCapability } = await import('./client');
  return callCapability(token, capabilityId, payload);
}

export { pendingCommands };
