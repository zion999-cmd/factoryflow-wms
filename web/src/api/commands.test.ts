import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  canonicalPayload, forgetPending, forgetSubmission, invoke, invokeRead, newCommandRef,
  pendingCommands, pendingRefFor, queryCommand, rememberPending, type PendingCommand,
} from './commands';

function pending(commandRef: string, principal: string, payload: Record<string, unknown> = {},
                 capabilityId = 'CAP-IE-002'): PendingCommand {
  return {
    commandRef,
    capabilityId,
    principal,
    payload: canonicalPayload(payload),
    createdAt: new Date().toISOString(),
  };
}

describe('command_ref lifecycle', () => {
  beforeEach(() => {
    sessionStorage.clear();
    vi.unstubAllGlobals();
  });

  it('creates bounded, unique references', () => {
    const first = newCommandRef('web');
    const second = newCommandRef('web');
    expect(first).not.toBe(second);
    expect(first.length).toBeLessThanOrEqual(64);
  });

  it('remembers an unknown outcome until it is resolved', () => {
    rememberPending(pending('c1', 'alice'));
    expect(pendingCommands('alice').map((row) => row.commandRef)).toEqual(['c1']);
    forgetPending('c1');
    expect(pendingCommands()).toEqual([]);
  });

  it('keeps pending records isolated per principal', () => {
    rememberPending(pending('c1', 'alice', { qty: '1' }));
    // The same business payload by another user is a different submission: it must not
    // inherit the first user's reference.
    expect(pendingRefFor('bob', 'CAP-IE-002', { qty: '1' })).toBeUndefined();
    expect(pendingRefFor('alice', 'CAP-IE-002', { qty: '1' })).toBe('c1');
    expect(pendingCommands('bob')).toEqual([]);
    expect(pendingCommands('alice')).toHaveLength(1);
  });

  it('matches a submission exactly, not by a lossy digest', () => {
    // Two payloads that differ only in a value a 32-bit hash could collide on (and that differ
    // only in key order for the control case).
    rememberPending(pending('c1', 'alice', { qty: '1', note: 'a' }));
    expect(pendingRefFor('alice', 'CAP-IE-002', { note: 'a', qty: '1' })).toBe('c1');
    expect(pendingRefFor('alice', 'CAP-IE-002', { qty: '2', note: 'a' })).toBeUndefined();
    expect(pendingRefFor('alice', 'CAP-IE-002', { qty: '1', note: 'b' })).toBeUndefined();
    // The stored form is the readable payload, so nothing is decided by a hash at all.
    expect(pendingCommands('alice')[0]?.payload).toBe('{"note":"a","qty":"1"}');
  });

  it('clears every record of one submission when it is answered', () => {
    rememberPending(pending('c1', 'alice', { qty: '1' }));
    rememberPending(pending('c2', 'alice', { qty: '1' }));
    rememberPending(pending('c3', 'alice', { qty: '9' }));
    forgetSubmission('alice', 'CAP-IE-002', { qty: '1' });
    expect(pendingCommands('alice').map((row) => row.commandRef)).toEqual(['c3']);
  });

  it('does not register anything for a read', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      text: async () => JSON.stringify({ result: { rows: [] } }),
    });
    vi.stubGlobal('fetch', fetchMock);
    const result = await invokeRead('token', 'CAP-MD-012', { action: 'list', entity: 'owner' });
    expect(result.result).toEqual({ rows: [] });
    // A failed or successful *read* is not a business submission: nothing may be pending.
    expect(pendingCommands()).toEqual([]);
    const body = JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body));
    expect(body.command_ref).toBeUndefined();
    vi.unstubAllGlobals();
  });

  it('keeps the reference when the write outcome is unknown', async () => {
    const fetchMock = vi.fn().mockRejectedValue(new Error('socket closed'));
    vi.stubGlobal('fetch', fetchMock);
    await expect(invoke('token', 'CAP-IE-002', { qty: '1' },
      { principal: 'alice' })).rejects.toThrow();
    expect(pendingCommands('alice')).toHaveLength(1);
    vi.unstubAllGlobals();
  });

  it('drops the reference when the server definitively refuses', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: false,
      status: 409,
      text: async () => JSON.stringify({ error: { code: 'CONFLICT', message: 'duplicate' } }),
    });
    vi.stubGlobal('fetch', fetchMock);
    await expect(invoke('token', 'CAP-IE-002', { qty: '1' },
      { principal: 'alice' })).rejects.toThrow();
    expect(pendingCommands('alice')).toEqual([]);
    vi.unstubAllGlobals();
  });

  it('reports the four answers about a reference apart', async () => {
    const respond = (status: number, body: unknown) => {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
        ok: status >= 200 && status < 300,
        status,
        text: async () => JSON.stringify(body),
      }));
    };

    respond(200, { command_ref: 'c1', capability_id: 'CAP-IE-002', result: { ok: true } });
    const executed = await queryCommand('token', 'c1');
    expect(executed.state).toBe('executed');

    respond(404, { detail: 'not found' });
    const missing = await queryCommand('token', 'c1');
    expect(missing.state).toBe('not_found');

    respond(403, { detail: 'forbidden' });
    const denied = await queryCommand('token', 'c1');
    expect(denied.state).toBe('denied');

    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')));
    const failed = await queryCommand('token', 'c1');
    expect(failed.state).toBe('failed');

    vi.unstubAllGlobals();
  });
});
