import { beforeEach, describe, expect, it, vi } from 'vitest';
import { newCommandRef, pendingCommands, rememberPending, forgetPending, lookupCommand } from './commands';

describe('command_ref lifecycle', () => {
  beforeEach(() => {
    sessionStorage.clear();
  });

  it('creates bounded, unique references', () => {
    const first = newCommandRef('web');
    const second = newCommandRef('web');
    expect(first).not.toBe(second);
    expect(first.length).toBeLessThanOrEqual(64);
  });

  it('remembers an unknown outcome until it is resolved', () => {
    rememberPending({ commandRef: 'c1', capabilityId: 'CAP-IE-002', createdAt: 'now' });
    expect(pendingCommands().map((row) => row.commandRef)).toEqual(['c1']);
    forgetPending('c1');
    expect(pendingCommands()).toEqual([]);
  });

  it('asks the server about a reference instead of assuming failure', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      text: async () => JSON.stringify({ command_ref: 'c1', result: { executed: true } }),
    });
    vi.stubGlobal('fetch', fetchMock);
    const result = await lookupCommand('token', 'c1');
    expect(result?.result).toEqual({ executed: true });
    expect(fetchMock).toHaveBeenCalledWith('/v1/commands/c1', expect.objectContaining({ method: 'GET' }));
    vi.unstubAllGlobals();
  });
});
