import { Component, computed, inject, input, output } from '@angular/core';
import { Router } from '@angular/router';
import { Condition, SearchQuery } from './api';
import { BULK_MAX } from './bulk-api';
import { openBulk } from './bulk-target';
import { Rights } from './rights';
import { SearchExport } from './search-export';

/** The engine takes 200 values in one `in` test. */
const IN_MAX = 200;

/**
 * The query of the ticked items of a list: the query of the list (its class, columns, date and order), and only these
 * items (a test on the field `id`, in groups of 200 ids at most).
 */
export function tickedQuery(list: SearchQuery, ids: readonly string[]): SearchQuery {
  const parts: Condition[] = [];
  for (let i = 0; i < ids.length; i += IN_MAX) {
    parts.push({ field: 'id', op: 'in', value: ids.slice(i, i + IN_MAX) });
  }
  const only: Condition = parts.length === 1 ? parts[0] : { or: parts };
  return { ...list, where: list.where ? { and: [list.where, only] } : only };
}

/**
 * The bulk bar of the item list (UX plan idea 10, step U10): it shows once an item is ticked, says how many are, and
 * opens the 3-step pages "Change items" and "Delete items" with the ticked items, as the search page does. The item
 * list draws the tick boxes only for a person who may change or delete items, and loads this bar on first tick.
 * "Export" downloads the ticked items, with the columns of the list.
 */
@Component({
  selector: 'app-items-bulk',
  imports: [SearchExport],
  styles: `
    :host { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2) var(--space-3); margin: var(--space-2) 0; padding: var(--space-2) var(--space-3); border: var(--stroke-1) solid var(--border); border-radius: var(--radius-md); background: var(--bg-sunken); }
    .count { margin: 0; font-weight: 600; }
  `,
  host: { role: 'region', 'aria-label': 'Ticked items' },
  template: `
    <p class="count" aria-live="polite">{{ ids().size }} ticked</p>
    @if (rights.can('update')) {
      <button type="button" [disabled]="tooMany()" (click)="open('update')">Change…</button>
    }
    @if (rights.can('delete')) {
      <button type="button" [disabled]="tooMany()" (click)="open('delete')">Delete…</button>
    }
    @if (exportQuery(); as q) {
      <app-search-export prefix="lb" [query]="q" what="the ticked items" />
    }
    <button type="button" class="link" (click)="cleared.emit()">Clear the ticks</button>
    @if (tooMany()) {
      <span class="muted">At most {{ max.toLocaleString('en') }} items at a time.</span>
    }
  `,
})
export class ItemsBulk {
  /** The ticked items. */
  readonly ids = input.required<ReadonlySet<string>>();
  /** The query of the list (null while it loads): "Export" keeps its columns and order. */
  readonly query = input<SearchQuery | null>(null);
  /** "Clear the ticks" was pressed. */
  readonly cleared = output();

  protected readonly rights = inject(Rights);
  private readonly router = inject(Router);
  protected readonly max = BULK_MAX;
  protected readonly tooMany = computed(() => this.ids().size > BULK_MAX);
  protected readonly exportQuery = computed(() => {
    const query = this.query();
    return query && !this.tooMany() ? tickedQuery(query, [...this.ids()]) : null;
  });

  protected open(page: 'delete' | 'update'): void {
    void openBulk(this.router, page, { ids: [...this.ids()] });
  }
}
