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
  rememberPending({ commandRef, capabilityId, createdAt: new Date().toISOString() });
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
