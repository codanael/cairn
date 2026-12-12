import { ChangeDetectionStrategy, Component, DestroyRef, ElementRef, ViewEncapsulation, computed, effect, inject, input, output, signal } from '@angular/core';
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
 * `c-truncate` on a long value (shown in full on hover and while its row has the focus, as is an organization tag),
 * `is-wrap` for a description.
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
    /* clip, not hidden: no scroll box, so the header row still sticks under the top bar. It keeps a wide table inside
       the region until the ResizeObserver below has made the region scroll (a frame or more later). */
    .c-table-scroll { overflow-x: clip; border-top: var(--stroke-1) solid var(--border); border-bottom: var(--stroke-1) solid var(--border); }
    .c-table-scroll--x { overflow: auto; max-height: var(--table-max-height, none); }
    .c-table-scroll:focus-visible { outline-offset: calc(-1 * var(--stroke-2)); }
    .c-table { width: 100%; border-collapse: separate; border-spacing: 0; }
    .c-table th, .c-table td { box-sizing: border-box; height: var(--row-compact); padding: 0 var(--space-3); text-align: left; vertical-align: middle; white-space: nowrap; border-bottom: var(--stroke-1) solid var(--border-subtle); }
    .c-table tbody th { font-weight: 400; }
    .c-table td.is-wrap { white-space: normal; min-width: 24ch; }
    .c-table thead th { position: sticky; top: var(--topbar-height); z-index: var(--z-sticky); background: var(--bg-surface); border-bottom-color: var(--border); font-size: 13px; font-weight: 600; color: var(--text-muted); }
    .c-table-scroll--x .c-table thead th { top: 0; }
    .c-table tbody :is(a, button, input, select, [tabindex]) { scroll-margin-top: var(--row-comfortable); }
    .c-table[data-density='comfortable'] th, .c-table[data-density='comfortable'] td { height: var(--row-comfortable); }
    .c-table tbody tr:hover { background: var(--bg-hover-subtle); }
    .c-table tbody tr:last-child > * { border-bottom: 0; }
    .c-table .is-num { text-align: right; font-variant-numeric: tabular-nums; }
    .c-truncate { display: block; max-width: var(--truncate); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .c-truncate:hover, .c-truncate:focus-within, .c-table tr:focus-within .c-truncate { white-space: normal; overflow-wrap: anywhere; }
    .c-table tr:focus-within .c-org { max-width: none; }
    .c-table__primary { font-weight: 600; }
    @media print {
      .c-table-scroll { overflow: visible; max-height: none; border: 0; }
      .c-table thead { display: table-header-group; }
      .c-table thead th { position: static; color: var(--text-strong); }
      .c-table th, .c-table td { white-space: normal; overflow-wrap: break-word; }
      .c-table tr { break-inside: avoid; }
      .c-truncate { white-space: normal; max-width: none; }
    }
  `,
})
export class Table {
  protected readonly prefs = inject(Prefs);
}

/**
 * The region around a data table, named and focusable. The rows scroll with the page, and the header row stays in
 * view under the top bar: one scroll bar, no scroll inside a scroll. Only a table wider than its region (a narrow
 * window) makes the region scroll, both ways, with the header row at its top; give the page `--table-max-height`
 * so it then fits in the window. When `top` changes (another page of the list), the rows start again at the first.
 */
@Component({
  selector: 'div[appTableScroll]',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'c-table-scroll', role: 'region', tabindex: '0', '[attr.aria-label]': 'label()', '[class.c-table-scroll--x]': 'wide()' },
  template: '<ng-content />',
})
export class TableScroll {
  readonly label = input.required<string>();
  /** Any value: a new value scrolls back to the first row. */
  readonly top = input<unknown>(null);
  /** The table is wider than the region. */
  protected readonly wide = signal(false);

  constructor() {
    const el = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
    let first = true;
    effect(() => {
      this.top();
      el.scrollTop = 0;
      if (!first && el.getBoundingClientRect().top < 0) {
        el.scrollIntoView();
      }
      first = false;
    });
    if (typeof ResizeObserver === 'undefined') {
      return;
    }
    const observer = new ResizeObserver(() => {
      const table = el.querySelector('table');
      if (table) {
        observer.observe(table);
        this.wide.set(table.offsetWidth > el.clientWidth + 1);
      }
    });
    observer.observe(el);
    inject(DestroyRef).onDestroy(() => observer.disconnect());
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
