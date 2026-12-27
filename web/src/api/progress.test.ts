import { test, expect, vi } from 'vitest';
import { readProgress } from './http';

test('助手断流不推断业务成功，保留最后一次完整回执', async()=>{
  const seen:unknown[]=[];
  const raw='{"state":"running"}\n{"state":"suc';
  const response=new Response(raw);
  vi.stubGlobal('fetch',vi.fn().mockResolvedValue(response));
  try {
    await expect(readProgress('/stream','token',new AbortController().signal,v=>seen.push(v))).rejects.toThrow('进度传输中断');
    expect(seen).toEqual([{state:'running'}]);
  } finally {vi.unstubAllGlobals();}
});
