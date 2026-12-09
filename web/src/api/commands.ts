/**
 * Command reference lifecycle (P0006.1 §2).
 *
 * One business submission = one `command_ref`, for its whole life. If the browser does not learn
 * the outcome (timeout, closed tab, network loss) the *first* thing to do is ask the server what
 * happened to that reference - never to fire a second write. The server replays the original
 * result for the same reference, which is what makes the retry below safe.
 *
 * Three rules keep the bookkeeping honest:
 * - **Reads are not commands.** Only a business write registers a pending reference, so a failed
 *   list/detail call cannot leave a phantom "unknown submission" behind.
 * - **Records are per principal.** The same payload submitted by two users are two different
 *   submissions; the next user on the same browser must never resume somebody else's write.
 * - **Matching is exact, not probabilistic.** The payload is stored (canonically serialised) and
 *   compared verbatim; a 32-bit digest collision must not be able to merge two submissions.
 */
import { ApiError } from './errors';
import { request } from './http';
import type { CapabilityEnvelope, CommandLookup } from './types';

const PENDING_KEY = 'ffwms.pending_commands';

export interface PendingCommand {
  commandRef: string;
  capabilityId: string;
  /** Which verified principal submitted it: references never cross principals. */
  principal: string;
  /** Canonical JSON of the business payload (exact match, no hashing). */
  payload: string;
  createdAt: string;
}

/** Canonical JSON: sorted keys, no `undefined`, so equal payloads serialise identically. */
export function canonicalPayload(payload: Record<string, unknown>): string {
  const stable = (value: unknown): unknown => {
    if (Array.isArray(value)) return value.map(stable);
    if (value && typeof value === 'object') {
      return Object.fromEntries(
        Object.entries(value as Record<string, unknown>)
          .filter(([, item]) => item !== undefined)
          .sort(([a], [b]) => a.localeCompare(b))
          .map(([key, item]) => [key, stable(item)]),
      );
    }
    return value;
  };
  return JSON.stringify(stable(payload));
}

function readPending(): PendingCommand[] {
  try {
    const raw = sessionStorage.getItem(PENDING_KEY);
    return raw ? (JSON.parse(raw) as PendingCommand[]) : [];
  } catch {
    return [];
  }
}

function writePending(rows: PendingCommand[]): void {
  try {
    sessionStorage.setItem(PENDING_KEY, JSON.stringify(rows));
  } catch {
    /* storage unavailable: the outcome check still works per request */
  }
}

export function rememberPending(command: PendingCommand): void {
  writePending([...readPending().filter((row) => row.commandRef !== command.commandRef), command]);
}

/** Forget one reference (any principal: references are unique). */
export function forgetPending(commandRef: string): void {
  writePending(readPending().filter((row) => row.commandRef !== commandRef));
}

/**
 * Forget *every* record of one logical submission: the reference that was answered plus any
 * earlier unresolved attempt for the same payload by the same principal.
 */
export function forgetSubmission(
  principal: string,
  capabilityId: string,
  payload: Record<string, unknown>,
): void {
  const wanted = canonicalPayload(payload);
  writePending(readPending().filter((row) => !(
    row.principal === principal
    && row.capabilityId === capabilityId
    && row.payload === wanted
  )));
}

export function pendingCommands(principal?: string): PendingCommand[] {
  const rows = readPending();
  return principal === undefined ? rows : rows.filter((row) => row.principal === principal);
}

/** The pending reference for this exact submission by this principal, if still unanswered. */
export function pendingRefFor(
  principal: string,
  capabilityId: string,
  payload: Record<string, unknown>,
): string | undefined {
  const wanted = canonicalPayload(payload);
  return readPending()
    .filter((row) => row.principal === principal
      && row.capabilityId === capabilityId
      && row.payload === wanted)
    .sort((a, b) => a.createdAt.localeCompare(b.createdAt))[0]?.commandRef;
}

/**
 * The pending reference for a submission whose payload *contains* its own `command_ref`.
 *
 * The recorded payload carries the reference (that is what the server received), while the caller
 * builds the submission without one. Comparing the payloads after removing `command_ref` is the
 * only way a retry can recognise its own earlier attempt - and recognising it is what prevents a
 * second business fact.
 */
export function pendingRefForIgnoringRef(
  principal: string,
  capabilityId: string,
  payload: Record<string, unknown>,
): string | undefined {
  const strip = (value: Record<string, unknown>) => {
    const copy = { ...value };
    delete copy.command_ref;
    return canonicalPayload(copy);
  };
  const wanted = strip(payload);
  return readPending()
    .filter((row) => row.principal === principal && row.capabilityId === capabilityId)
    .filter((row) => {
      try {
        return strip(JSON.parse(row.payload) as Record<string, unknown>) === wanted;
      } catch {
        return false;
      }
    })
    .sort((a, b) => a.createdAt.localeCompare(b.createdAt))[0]?.commandRef;
}

export function newCommandRef(prefix = 'web'): string {
  const random = globalThis.crypto?.randomUUID?.().replace(/-/g, '') ?? Math.random().toString(16).slice(2);
  return `${prefix}-${Date.now().toString(36)}-${random}`.slice(0, 64);
}

export interface InvokeOptions {
  approvalToken?: string;
  commandRef?: string;
  signal?: AbortSignal;
}

export interface InvokeResult<T> extends CapabilityEnvelope<T> {
  /** true when this call was a retry of an earlier attempt with the same command_ref */
  retried?: boolean;
}

/**
 * A **business write**: registers the reference before sending, because a crash between "sent"
 * and "answered" is exactly the case this bookkeeping exists for.
 */
export async function invoke<T = unknown>(
  token: string | null,
  capabilityId: string,
  payload: Record<string, unknown>,
  options: InvokeOptions & { principal?: string } = {},
): Promise<InvokeResult<T>> {
  const commandRef = options.commandRef ?? newCommandRef();
  rememberPending({
    commandRef,
    capabilityId,
    principal: options.principal ?? 'anonymous',
    payload: canonicalPayload(payload),
    createdAt: new Date().toISOString(),
  });
  const body: Record<string, unknown> = { payload, command_ref: commandRef };
  if (options.approvalToken) body.approval_token = options.approvalToken;
  try {
    const { data } = await request<CapabilityEnvelope<T>>(`/v1/capabilities/${capabilityId}`, {
      method: 'POST',
      body,
      token,
      signal: options.signal,
    });
    return { ...data, retried: options.commandRef !== undefined };
  } catch (error) {
    if (error instanceof ApiError && error.kind === 'validation') {
      // A refusal is a definitive answer: this reference is settled, nothing is pending.
      forgetPending(commandRef);
    } else if (error instanceof ApiError && error.kind === 'auth') {
      // Not sent under this identity: drop it rather than keep a phantom submission.
      forgetPending(commandRef);
    }
    // Network and 5xx keep the reference: the server may have committed before failing.
    throw error;
  }
}

/**
 * A **read**: same endpoint, same authorisation, but no command reference is created and nothing
 * is registered as pending. A failed read is a failed read - there is no business fact to recover.
 */
export async function invokeRead<T = unknown>(
  token: string | null,
  capabilityId: string,
  payload: Record<string, unknown>,
  options: { signal?: AbortSignal } = {},
): Promise<CapabilityEnvelope<T>> {
  const { data } = await request<CapabilityEnvelope<T>>(`/v1/capabilities/${capabilityId}`, {
    method: 'POST',
    body: { payload },
    token,
    signal: options.signal,
  });
  return data;
}

/**
 * What the server says about one reference.
 *
 * `not_found` is *only* "this query found nothing": the request may still be in flight, or have
 * failed before reaching the server. It is never treated as proof that nothing happened.
 */
export type CommandQuery =
  | { state: 'executed'; lookup: CommandLookup }
  | { state: 'not_found' }
  | { state: 'denied'; error: ApiError }
  | { state: 'failed'; error: unknown };

export async function queryCommand(
  token: string | null,
  commandRef: string,
  options: { signal?: AbortSignal } = {},
): Promise<CommandQuery> {
  try {
    const { data } = await request<CommandLookup>(`/v1/commands/${commandRef}`, {
      token,
      signal: options.signal,
    });
    return { state: 'executed', lookup: data };
  } catch (error) {
    if (error instanceof ApiError) {
      if (error.status === 404) return { state: 'not_found' };
      if (error.kind === 'auth') return { state: 'denied', error };
    }
    return { state: 'failed', error };
  }
}
