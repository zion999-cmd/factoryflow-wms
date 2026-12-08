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

  it('reuses the earlier reference on a legal retry', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')));
    const { result } = renderHook(() => useSubmission());
    await act(async () => {
      await result.current.write('CAP-IE-002', { qty: '2' });
    });
    const first = pendingCommands('alice')[0]?.commandRef;
    expect(first).toBeTruthy();

    const fetchMock = respondOnce(200, { result: { ok: true } });
    vi.stubGlobal('fetch', fetchMock);
    await act(async () => {
      await result.current.write('CAP-IE-002', { qty: '2' });
    });
    const body = JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body));
    expect(body.command_ref).toBe(first);
    expect(pendingCommands('alice')).toEqual([]);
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
    expect(notFound).toContain('未找到');
    // A 404 must never be presented as "the write did not happen".
    expect(notFound).not.toContain('未执行');
    expect(describeSettlement({ kind: 'executed', commandRef: 'c1', result: {} }))
      .toContain('已执行');
    expect(describeSettlement({
      kind: 'denied', commandRef: 'c1',
      error: { name: 'ApiError', message: 'x', kind: 'auth', status: 403 } as never,
    })).toContain('无权');
    expect(describeSettlement({ kind: 'failed', commandRef: 'c1', error: new Error('boom') }))
      .toContain('仍为未知');
  });
});
