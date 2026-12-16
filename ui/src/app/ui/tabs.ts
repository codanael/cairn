import { ChangeDetectionStrategy, Component, ViewEncapsulation, input } from '@angular/core';
import { RouterLink } from '@angular/router';

/** One tab: the value of the address key, its words, and a count when the count calls for action (never 0). */
export interface TabLink {
  readonly key: string;
  readonly label: string;
  readonly count?: number | null;
}

/**
 * Views of one page, each with its own address (docs/design-system/components/Tabs, "As in-page views"): links that
 * set the query key `param` (`?tab=security`), the current one with `aria-current="page"`. As they are links, the
 * back and forward buttons of the browser move between the tabs, and a tab opens in a new window. The other keys
 * of the address stay. A count shows only when it is more than 0. The list scrolls sideways when the words do not
 * fit; it does not print.
 *
 * `<nav appTabs label="Views of this item" [tabs]="tabs()" [current]="tab()"></nav>`
 */
@Component({
  selector: 'nav[appTabs]',
  imports: [RouterLink],
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-tabs', '[attr.aria-label]': 'label()' },
  template: `
    @for (t of tabs(); track t.key) {
      <a
        class="c-tab"
        [routerLink]="[]"
        [queryParams]="query(t.key)"
        queryParamsHandling="merge"
        [attr.aria-current]="t.key === current() ? 'page' : null"
        >{{ t.label }}
        @if (t.count) {
          <span class="c-tab__count">({{ t.count }})</span>
        }
      </a>
    }
  `,
  styles: `
    .c-tabs { display: flex; gap: var(--space-1); margin: 0 0 var(--space-5); overflow-x: auto; border-bottom: var(--stroke-1) solid var(--border); scrollbar-width: thin; }
    .c-tab { position: relative; display: inline-flex; align-items: center; gap: var(--space-1); height: 40px; padding: 0 var(--space-3); color: var(--text-muted); font-weight: 500; white-space: nowrap; text-decoration: none; }
    .c-tab:hover { color: var(--text-strong); text-decoration: none; }
    .c-tab[aria-current="page"] { color: var(--text-strong); font-weight: 600; box-shadow: inset 0 calc(-1 * var(--stroke-2)) 0 var(--accent); }
    .c-tab:focus-visible { outline-offset: -2px; }
    .c-tab__count { font-size: 12px; font-weight: 400; color: var(--text-muted); font-variant-numeric: tabular-nums; }
    @media print { .c-tabs { display: none !important; } }
  `,
})
export class Tabs {
  /** The name of the navigation, for screen readers. */
  readonly label = input.required<string>();
  readonly tabs = input.required<readonly TabLink[]>();
  /** The key of the tab shown now. */
  readonly current = input.required<string>();
  /** The query key of the address that holds the tab. */
  readonly param = input('tab');

  protected query(key: string): Record<string, string> {
    return { [this.param()]: key };
  }
}
