import { Router } from '@angular/router';
import { SearchQuery } from './api';
import { BULK_STATE, BulkTarget } from './bulk-api';

// The items of a bulk change (roadmap 6.7, ADR 0060), shared by the pages "Delete items" and "Change items".

/** The ids of a text: every UUID in it, each once, in their order. */
export function idsOf(text: string): string[] {
  const found = text.toLowerCase().match(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/g) ?? [];
  return [...new Set(found)];
}

/** The items chosen on the search page, from the history state of the page, or null. */
export function chosenOf(state: unknown): BulkTarget | null {
  if (typeof state !== 'object' || state === null || !(BULK_STATE in state)) {
    return null;
  }
  const value: unknown = (state as Record<string, unknown>)[BULK_STATE];
  if (typeof value !== 'object' || value === null) {
    return null;
  }
  if ('ids' in value && Array.isArray(value.ids) && value.ids.every((x) => typeof x === 'string') && value.ids.length > 0) {
    return { ids: value.ids as string[] };
  }
  if ('query' in value && typeof value.query === 'object' && value.query !== null) {
    return { query: value.query as SearchQuery };
  }
  return null;
}

/**
 * Open the page "Change items" (`update`) or "Delete items" (`delete`) with these items: the ticked ones, or every
 * result of a query. The search page and the bulk bar of the item list use it.
 */
export function openBulk(router: Router, page: 'delete' | 'update', target: BulkTarget): Promise<boolean> {
  return router.navigate([`/bulk/${page}`], { state: { [BULK_STATE]: target } });
}
