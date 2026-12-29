/**
 * The page-local business context a copilot needs (P0006.3 §16).
 *
 * Each console screen publishes *what the operator is looking at* - the warehouse, the open
 * document, the selected task or stock row - through one store, so the copilot panel can show the
 * same facts the screen shows. Three rules keep it honest:
 *
 * - **references, not snapshots.** The context carries ids and codes; it never carries a stock
 *   figure the copilot could quote as truth (it must re-read through the capability API);
 * - **no authority is implied.** Listing an object here does not authorise anything: every copilot
 *   query or action re-enters the same capability boundary as the user;
 * - **it clears.** Leaving a screen clears its context, so a stale document never leaks into the
 *   next page's conversation.
 */
import { useEffect } from 'react';

export interface PageBusinessContext {
  module: string;
  warehouseId?: number | null;
  ownerId?: number | null;
  /** the document/object the screen is currently about */
  subject?: {
    kind: 'inbound_order' | 'receipt' | 'outbound_order' | 'shipment' | 'task' | 'stock'
      | 'customer_statement' | 'supplier_statement' | 'hu' | 'count_plan' | 'return_order' | 'reverse_document' | 'transfer_order';
    id: number | string;
    label: string;
    state?: string | null;
  };
  /** a selected business row, when the screen has one */
  row?: { kind: string; label: string };
  /** the exception the operator is looking at, when there is one */
  exception?: string | null;
}

let current: PageBusinessContext | null = null;
const listeners = new Set<() => void>();

export function publishPageContext(next: PageBusinessContext | null): void {
  current = next;
  listeners.forEach((listener) => listener());
}

export function currentPageContext(): PageBusinessContext | null {
  return current;
}

export function subscribePageContext(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Publish on mount/update, clear on unmount: a screen never leaves its context behind. */
export function usePageBusinessContext(context: PageBusinessContext): void {
  const key = JSON.stringify(context);
  useEffect(() => {
    publishPageContext(JSON.parse(key) as PageBusinessContext);
    return () => publishPageContext(null);
  }, [key]);
}
