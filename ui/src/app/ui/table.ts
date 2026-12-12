import { ChangeDetectionStrategy, Component, ElementRef, ViewEncapsulation, computed, effect, inject, input, output } from '@angular/core';
import { Icon } from './icon';
import { arrowDown } from './icons/arrow-down';
import { arrowUp } from './icons/arrow-up';
import { arrowUpDown } from './icons/arrow-up-down';
import { Prefs } from './prefs';

/** The way a column is sorted, as `aria-sort` says it. */
export type SortDirection = 'ascending' | 'descending';

/**
 * A data table of the design system (docs/design-system/components/DataTable). The page keeps its own `table`,
 * caption, `th scope` and cells; this adds the style and the row height the person chose (compact by default,
 * kept by Prefs only when they change it). Cells: `is-num` for numbers (right aligned, same width figures),
 * `c-truncate` on a long value (shown in full on hover and on focus), `is-wrap` for a description.
 *
 * `<div appTableScroll label="Configuration items"><table appTable>…</table></div>`
 */
@Component({
  // On the native element, so it keeps its role and its caption (docs/ui-design.md, shared components).
  selector: 'table[appTable]',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-table', '[attr.data-density]': 'prefs.density()' },
  template: '<ng-content />',
  styles: `
    .c-table-scroll { overflow: auto; max-height: var(--table-max-height, none); border-top: var(--stroke-1) solid var(--border); border-bottom: var(--stroke-1) solid var(--border); scroll-padding-top: var(--row-comfortable); }
    .c-table-scroll:focus-visible { outline-offset: calc(-1 * var(--stroke-2)); }
    .c-table { width: 100%; border-collapse: separate; border-spacing: 0; }
    .c-table th, .c-table td { box-sizing: border-box; height: var(--row-compact); padding: 0 var(--space-3); text-align: left; vertical-align: middle; white-space: nowrap; border-bottom: var(--stroke-1) solid var(--border-subtle); }
    .c-table tbody th { font-weight: 400; }
    .c-table td.is-wrap { white-space: normal; min-width: 24ch; }
    .c-table thead th { position: sticky; top: 0; z-index: var(--z-sticky); background: var(--bg-surface); border-bottom-color: var(--border); font-size: 13px; font-weight: 600; color: var(--text-muted); }
    .c-table[data-density='comfortable'] th, .c-table[data-density='comfortable'] td { height: var(--row-comfortable); }
    .c-table tbody tr:hover { background: var(--bg-hover-subtle); }
    .c-table tbody tr:last-child > * { border-bottom: 0; }
    .c-table .is-num { text-align: right; font-variant-numeric: tabular-nums; }
    .c-truncate { display: block; max-width: var(--truncate); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .c-truncate:hover, .c-truncate:focus-visible, .c-truncate:focus-within { white-space: normal; overflow-wrap: anywhere; }
    .c-table__primary { font-weight: 600; }
    @media print {
      .c-table-scroll { overflow: visible; max-height: none; border: 0; }
      .c-table thead { display: table-header-group; }
      .c-table thead th { position: static; color: var(--text-strong); }
      .c-table tr { break-inside: avoid; }
      .c-truncate { white-space: normal; max-width: none; }
    }
  `,
})
export class Table {
  protected readonly prefs = inject(Prefs);
}

/**
 * The scroll region around a data table: the header row stays at its top while the rows scroll, and a table wider
 * than the window scrolls sideways here, not the page. It is focusable, so the arrow keys scroll it, and named.
 * Give the page `--table-max-height` so the table fits in the window. When `top` changes (another page of the
 * list), the region goes back to its first row.
 */
@Component({
  selector: 'div[appTableScroll]',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'c-table-scroll', role: 'region', tabindex: '0', '[attr.aria-label]': 'label()' },
  template: '<ng-content />',
})
export class TableScroll {
  readonly label = input.required<string>();
  /** Any value: a new value scrolls the region back to its first row. */
  readonly top = input<unknown>(null);

  constructor() {
    const el = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
    effect(() => {
      this.top();
      el.scrollTop = 0;
    });
  }
}

/**
 * A column header that sorts: a button with the words of the column and an arrow. The header says how the column is
 * sorted (`aria-sort`); a click asks for the other way, or ascending first.
 *
 * `<th scope="col" appSort [sorted]="dir" (sortChange)="sortBy('name', $event)">Name</th>`
 */
@Component({
  selector: 'th[appSort]',
  imports: [Icon],
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { '[attr.aria-sort]': 'sorted()' },
  template: `<button type="button" class="c-table__sort" (click)="sortChange.emit(next())"><ng-content /><app-icon [icon]="icon()" size="sm" /></button>`,
  styles: `
    .c-table__sort { display: inline-flex; align-items: center; gap: var(--space-1); margin: 0 -4px; padding: 2px 4px; border: 0; border-radius: var(--radius-sm); background: none; color: inherit; font: inherit; cursor: pointer; }
    .c-table__sort:hover { background: none; color: var(--text-strong); }
    .c-table__sort .c-icon { opacity: 0; }
    .c-table__sort:hover .c-icon, .c-table__sort:focus-visible .c-icon, [aria-sort] > .c-table__sort .c-icon { opacity: 1; }
    [aria-sort] > .c-table__sort { color: var(--text-strong); }
    .is-num > .c-table__sort { flex-direction: row-reverse; }
    @media print { .c-table__sort .c-icon { display: none; } }
  `,
})
export class SortHeader {
  readonly sorted = input<SortDirection | null>(null);
  readonly sortChange = output<SortDirection>();

  protected readonly next = computed<SortDirection>(() => (this.sorted() === 'ascending' ? 'descending' : 'ascending'));
  protected readonly icon = computed(() => {
    const sorted = this.sorted();
    return sorted === 'ascending' ? arrowUp : sorted === 'descending' ? arrowDown : arrowUpDown;
  });
}
