import { ChangeDetectionStrategy, Component, ViewEncapsulation, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';

/**
 * Previous and Next under a list (docs/design-system/components/Pagination), as links that keep the other query
 * parameters (search, filters) and change only `offset`. On the first or the last page the word stays, not as a link.
 * A list that pages only up to an offset (the search engine) gives `maxOffset`: there is no Next past it, and the pages
 * still count the whole list ("Page 201 of 1200"), so the page says how far the list goes.
 *
 * `<nav appPagination [offset]="p.offset" [limit]="p.limit" [shown]="p.items.length" [total]="p.total"></nav>`
 */
@Component({
  // On the native element, so it keeps its landmark role and its name "Pages".
  selector: 'nav[appPagination]',
  imports: [RouterLink],
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-pagination', 'aria-label': 'Pages' },
  template: `
    @if (offset() > 0) {
      <a class="c-pagination__link" [routerLink]="[]" [queryParams]="{ offset: previous() || null }" queryParamsHandling="merge" rel="prev">Previous</a>
    } @else {
      <span class="c-pagination__link" aria-disabled="true">Previous</span>
    }
    @if (pages() > 1) {
      <span class="c-pagination__page">Page {{ current() }} of {{ pages() }}</span>
    }
    @if (hasNext()) {
      <a class="c-pagination__link" [routerLink]="[]" [queryParams]="{ offset: offset() + limit() }" queryParamsHandling="merge" rel="next">Next</a>
    } @else {
      <span class="c-pagination__link" aria-disabled="true">Next</span>
    }
  `,
  styles: `
    .c-pagination { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2) var(--space-4); margin: 0; padding: var(--space-3) 0; font-size: 13px; }
    .c-pagination__page { color: var(--text-muted); font-variant-numeric: tabular-nums; }
    .c-pagination__link[aria-disabled='true'] { color: var(--text-disabled); }
    @media print { .c-pagination { display: none; } }
  `,
})
export class Pagination {
  /** The index of the first item shown, from 0. */
  readonly offset = input.required<number>();
  /** The items per page. */
  readonly limit = input.required<number>();
  /** The items on this page. */
  readonly shown = input.required<number>();
  /** The items of the whole list. */
  readonly total = input.required<number>();
  /** The last offset the list can show, if it has one: no Next to a page that starts past it. */
  readonly maxOffset = input<number | null>(null);

  protected readonly hasNext = computed(() => {
    const max = this.maxOffset();
    return this.offset() + this.shown() < this.total() && (max === null || this.offset() + this.limit() <= max);
  });

  protected readonly previous = computed(() => Math.max(0, this.offset() - this.limit()));
  protected readonly pages = computed(() => Math.max(1, Math.ceil(this.total() / Math.max(1, this.limit()))));
  protected readonly current = computed(() => Math.min(this.pages(), Math.floor(this.offset() / Math.max(1, this.limit())) + 1));
}
