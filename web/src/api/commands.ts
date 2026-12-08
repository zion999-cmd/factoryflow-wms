/**
 * Command reference lifecycle (P0006.1 §6).
 *
 * A write is sent with a `command_ref`. If the browser does not learn the outcome (timeout,
 * closed tab, network loss) the *first* thing to do is ask the server what happened to that
 * reference - never to fire a second write. The server replays the original result for the
 * same reference, which is what makes the retry below safe.
 */
import { request } from './http';
import type { CapabilityEnvelope, CommandLookup } from './types';

const PENDING_KEY = 'ffwms.pending_commands';

export interface PendingCommand {
  commandRef: string;
  capabilityId: string;
  createdAt: string;
  payloadDigest?: string;
}

/**
 * Stable fingerprint of a write payload, so a *legal retry* can find its original reference.
 * Keys are sorted: the same business submission must map to the same digest regardless of
 * object insertion order.
 */
export function digestPayload(payload: Record<string, unknown>): string {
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
  const text = JSON.stringify(stable(payload));
  let hash = 0;
  for (let index = 0; index < text.length; index += 1) {
    hash = (hash * 31 + text.charCodeAt(index)) | 0;
  }
  return `${text.length}-${(hash >>> 0).toString(36)}`;
}

/** The pending reference for this exact submission, if one is still unanswered. */
export function pendingRefFor(capabilityId: string, payload: Record<string, unknown>):
  string | undefined {
  const digest = digestPayload(payload);
  return readPending()
    .filter((row) => row.capabilityId === capabilityId && row.payloadDigest === digest)
    .sort((a, b) => a.createdAt.localeCompare(b.createdAt))[0]?.commandRef;
}

export function newCommandRef(prefix = 'web'): string {
  const random = globalThis.crypto?.randomUUID?.().replace(/-/g, '') ?? Math.random().toString(16).slice(2);
  return `${prefix}-${Date.now().toString(36)}-${random}`.slice(0, 64);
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

export function forgetPending(commandRef: string): void {
  writePending(readPending().filter((row) => row.commandRef !== commandRef));
}

export function pendingCommands(): PendingCommand[] {
  return readPending();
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

export async function invoke<T = unknown>(
  token: string | null,
  capabilityId: string,
  payload: Record<string, unknown>,
  options: InvokeOptions = {},
): Promise<InvokeResult<T>> {
  const commandRef = options.commandRef ?? newCommandRef();
  rememberPending({
    commandRef,
    capabilityId,
    createdAt: new Date().toISOString(),
    payloadDigest: digestPayload(payload),
  });
  const body: Record<string, unknown> = { payload, command_ref: commandRef };
  if (options.approvalToken) body.approval_token = options.approvalToken;
  const { data } = await request<CapabilityEnvelope<T>>(`/v1/capabilities/${capabilityId}`, {
    method: 'POST',
    body,
    token,
    signal: options.signal,
  });
  forgetPending(commandRef);
  return { ...data, retried: options.commandRef !== undefined };
}

/** Ask the server what happened to a reference (used after an unknown outcome). */
export async function lookupCommand(token: string | null, commandRef: string): Promise<CommandLookup | null> {
  try {
    const { data } = await request<CommandLookup>(`/v1/commands/${commandRef}`, { token });
    return data;
  } catch {
    // 404 means "the server never processed it"; anything else stays unknown.
    return null;
  }
}
