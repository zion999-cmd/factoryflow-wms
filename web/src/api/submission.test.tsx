/**
 * Integration tests for the submission lifecycle (P0006.1 §2).
 *
 * These exercise the real module against a session-provided principal and a stubbed transport,
 * because what is being checked is the *bookkeeping*: which references exist, for whom, and what
 * the operator is told. The HTTP layer itself is covered by `commands.test.ts` and by the
 * browser scenarios G/I.
 */
import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useSubmission, describeSettlement } from './submission';
import { pendingCommands, rememberPending, canonicalPayload } from './commands';

const session = { principal_id: 'alice' };

vi.mock('../app/session-context', () => ({
  useSession: () => ({ token: 'token', session, scope: {}, scopeGeneration: 0 }),
}));

function respondOnce(status: number, body: unknown) {
  return vi.fn().mockResolvedValue({
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(body),
  });
}

describe('submission lifecycle', () => {
  beforeEach(() => {
    sessionStorage.clear();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('reports an unknown outcome without clearing the reference', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')));
    const { result } = renderHook(() => useSubmission());
    let outcome;
    await act(async () => {
      outcome = await result.current.write('CAP-IE-002', { qty: '1' });
    });
    expect(outcome).toMatchObject({ kind: 'unknown' });
    expect(pendingCommands('alice')).toHaveLength(1);
  });

  it('clears everything for the submission when the retry succeeds', async () => {
    // An earlier attempt left a reference behind for the same business payload.
    rememberPending({
      commandRef: 'old-ref', capabilityId: 'CAP-IE-002', principal: 'alice',
      payload: canonicalPayload({ qty: '1' }), createdAt: '2000-01-01T00:00:00.000Z',
    });
    vi.stubGlobal('fetch', respondOnce(200, { result: { ok: true } }));
    const { result } = renderHook(() => useSubmission());
    await act(async () => {
      await result.current.write('CAP-IE-002', { qty: '1' });
    });
    // Both the answered reference and the earlier one are gone: nothing is left pending.
    expect(pendingCommands('alice')).toEqual([]);
  });

  it('keeps concurrent retries on one original reference while the query is pending', async () => {
    const payload = { name: '供应商' };
    rememberPending({ principal: 'alice', capabilityId: 'CAP-CFG-007',
      payload: canonicalPayload(payload), commandRef: 'original', createdAt: new Date().toISOString() });
    const { result } = renderHook(() => useSubmission());
    const transport = vi.fn(async (url: string) => String(url).startsWith('/v1/commands/')
      ? { ok: false, status: 404, text: async () => '{}' }
      : { ok: true, status: 200, text: async () => '{"result":{"ok":true}}' });
    vi.stubGlobal('fetch', transport);
    await act(async () => {
      const [first, second] = await Promise.all([
        result.current.write('CAP-CFG-007', payload, { commandRef: 'another' }),
        result.current.write('CAP-CFG-007', payload),
      ]);
      expect(second).toMatchObject({ kind: 'duplicate', record: { state: 'sending', commandRef: 'original' } });
      expect(first).toMatchObject({ kind: 'done', record: { commandRef: 'original' } });
    });
    expect(transport).toHaveBeenCalledTimes(2);
    expect(pendingCommands('alice')).toEqual([]);
  });

  it('asks the server about the earlier attempt before re-sending (GET → POST)', async () => {
    // The first attempt lost its response.
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')));
    const { result } = renderHook(() => useSubmission());
    await act(async () => {
      await result.current.write('CAP-IE-002', { qty: '2' });
    });
    const first = pendingCommands('alice')[0]?.commandRef;
    expect(first).toBeTruthy();

    // The retry must look the reference up first; 404 says "found nothing", so the send follows.
    const calls: { method?: string; url: string; body?: unknown }[] = [];
    const fetchMock = vi.fn(async (url: string, init: { method?: string; body?: string }) => {
      calls.push({ method: init?.method, url: String(url), body: init?.body });
      if (String(url).startsWith('/v1/commands/')) {
        return { ok: false, status: 404, text: async () => JSON.stringify({ detail: 'not found' }) };
      }
      return { ok: true, status: 200, text: async () => JSON.stringify({ result: { ok: true } }) };
    });
    vi.stubGlobal('fetch', fetchMock);
    await act(async () => {
      await result.current.write('CAP-IE-002', { qty: '2' });
    });

    // Order matters: a query, then - only because it was not found - the send.
    expect(calls.map((call) => `${call.method} ${call.url.split('?')[0]}`)).toEqual([
      `GET /v1/commands/${first}`,
      'POST /v1/capabilities/CAP-IE-002',
    ]);
    const send = JSON.parse(String(calls[1]?.body));
    expect(send.command_ref).toBe(first);
    expect(pendingCommands('alice')).toEqual([]);
  });

  it('recovers an already executed submission without sending a write', async () => {
    rememberPending({
      commandRef: 'executed-ref', capabilityId: 'CAP-IE-002', principal: 'alice',
      payload: canonicalPayload({ qty: '7' }), createdAt: '2000-01-01T00:00:00.000Z',
    });
    const calls: string[] = [];
    vi.stubGlobal('fetch', vi.fn(async (url: string, init: { method?: string }) => {
      calls.push(`${init?.method} ${String(url)}`);
      return {
        ok: true, status: 200,
        text: async () => JSON.stringify({
          command_ref: 'executed-ref', capability_id: 'CAP-IE-002', result: { ok: true },
        }),
      };
    }));
    const { result } = renderHook(() => useSubmission());
    let outcome;
    await act(async () => {
      outcome = await result.current.write('CAP-IE-002', { qty: '7' });
    });
    // The write was already executed: the screen gets the real result and nothing is sent again.
    expect(outcome).toMatchObject({ kind: 'done' });
    expect(calls).toEqual(['GET /v1/commands/executed-ref']);
    expect(pendingCommands('alice')).toEqual([]);
  });

  it('keeps an unknown outcome when the lookup is denied or fails, and sends nothing', async () => {
    for (const status of [403, 500]) {
      sessionStorage.clear();
      rememberPending({
        commandRef: `ref-${status}`, capabilityId: 'CAP-IE-002', principal: 'alice',
        payload: canonicalPayload({ qty: '5' }), createdAt: '2000-01-01T00:00:00.000Z',
      });
      const calls: string[] = [];
      vi.stubGlobal('fetch', vi.fn(async (url: string, init: { method?: string }) => {
        calls.push(`${init?.method} ${String(url)}`);
        return { ok: false, status, text: async () => JSON.stringify({ detail: 'no' }) };
      }));
      const { result } = renderHook(() => useSubmission());
      let outcome;
      await act(async () => {
        outcome = await result.current.write('CAP-IE-002', { qty: '5' });
      });
      expect(outcome).toMatchObject({ kind: 'unknown' });
      // Only the query ran: a second write would risk a duplicate business fact.
      expect(calls).toEqual([`GET /v1/commands/ref-${status}`]);
      expect(pendingCommands('alice')).toHaveLength(1);
    }
  });

  it('does not borrow another principal’s pending reference', async () => {
    rememberPending({
      commandRef: 'bob-ref', capabilityId: 'CAP-IE-002', principal: 'bob',
      payload: canonicalPayload({ qty: '3' }), createdAt: '2000-01-01T00:00:00.000Z',
    });
    const fetchMock = respondOnce(200, { result: { ok: true } });
    vi.stubGlobal('fetch', fetchMock);
    const { result } = renderHook(() => useSubmission());
    await act(async () => {
      await result.current.write('CAP-IE-002', { qty: '3' });
    });
    const body = JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body));
    expect(body.command_ref).not.toBe('bob-ref');
    // Bob's record is untouched: his submission is still his to settle.
    await waitFor(() => expect(pendingCommands('bob')).toHaveLength(1));
  });

  it('keeps a reference when the query is denied or fails, and clears it when executed', async () => {
    rememberPending({
      commandRef: 'mine', capabilityId: 'CAP-IE-002', principal: 'alice',
      payload: canonicalPayload({ qty: '1' }), createdAt: '2000-01-01T00:00:00.000Z',
    });
    const { result } = renderHook(() => useSubmission());

    vi.stubGlobal('fetch', respondOnce(403, { detail: 'forbidden' }));
    await act(async () => {
      const settlement = await result.current.reconcile('mine');
      expect(settlement.kind).toBe('denied');
    });
    expect(pendingCommands('alice')).toHaveLength(1);

    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')));
    await act(async () => {
      const settlement = await result.current.reconcile('mine');
      expect(settlement.kind).toBe('failed');
    });
    expect(pendingCommands('alice')).toHaveLength(1);

    vi.stubGlobal('fetch', respondOnce(404, { detail: 'not found' }));
    await act(async () => {
      const settlement = await result.current.reconcile('mine');
      expect(settlement.kind).toBe('not_found');
    });
    // "Not found" is not proof of anything: the reference is kept.
    expect(pendingCommands('alice')).toHaveLength(1);

    vi.stubGlobal('fetch', respondOnce(200, {
      command_ref: 'mine', capability_id: 'CAP-IE-002', result: { ok: true },
    }));
    await act(async () => {
      const settlement = await result.current.reconcile('mine');
      expect(settlement.kind).toBe('executed');
    });
    expect(pendingCommands('alice')).toEqual([]);
  });

  it('describes the four answers in the operator’s language', () => {
    const notFound = describeSettlement({ kind: 'not_found', commandRef: 'c1' });
    // The operator is told the operation is not *confirmed*, never that it did not happen.
    expect(notFound).toContain('暂未查到');
    expect(notFound).not.toContain('未执行');
    expect(describeSettlement({ kind: 'executed', commandRef: 'c1', result: {} }))
      .toContain('已由系统完成');
    expect(describeSettlement({
      kind: 'denied', commandRef: 'c1',
      error: { name: 'ApiError', message: 'x', kind: 'auth', status: 403 } as never,
    })).toContain('无权');
    expect(describeSettlement({ kind: 'failed', commandRef: 'c1', error: new Error('boom') }))
      .toContain('仍未确认');
  });
});
