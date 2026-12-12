import { ChangeDetectionStrategy, Component, ViewEncapsulation, input } from '@angular/core';

/**
 * The top of a page (docs/design-system/components/PageHeader): an optional breadcrumb, then the title row with the
 * `h1` (text only) and its meta line on the left and the page actions on the right, then an optional section
 * navigation. It is a `header` inside `main`, so it is not a second banner. An empty meta line or action area takes
 * no room. Titles wrap; they are never cut.
 *
 * ```html
 * <header appPageHeader heading="Configuration items">
 *   <nav appBreadcrumb [crumbs]="…"></nav>
 *   <ng-container ngProjectAs="[pageMeta]">…</ng-container>
 *   <ng-container ngProjectAs="[pageActions]">…</ng-container>
 * </header>
 * ```
 */
@Component({
  selector: 'header[appPageHeader]',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-page-header' },
  template: `
    <ng-content select="[appBreadcrumb]" />
    <div class="c-page-header__row">
      <div class="c-page-header__title">
        <h1>{{ heading() }}</h1>
        <div class="c-page-header__meta"><ng-content select="[pageMeta]" /></div>
      </div>
      <div class="c-page-header__actions"><ng-content select="[pageActions]" /></div>
    </div>
    <ng-content />
  `,
  styles: `
    .c-page-header { display: block; padding: 0 0 var(--space-4); margin-bottom: var(--space-4); border-bottom: var(--stroke-1) solid var(--border); }
    .c-page-header__row { display: flex; flex-wrap: wrap; align-items: flex-start; gap: var(--space-3) var(--space-6); margin-top: var(--space-1); }
    .c-page-header__title { flex: 1 1 320px; min-width: 0; }
    .c-page-header__title h1 { margin: 0; overflow-wrap: anywhere; }
    .c-page-header__meta { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-1) var(--space-3); margin-top: var(--space-1); color: var(--text-muted); font-size: 13px; line-height: 20px; }
    .c-page-header__actions { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2) var(--space-4); }
    .c-page-header__meta:empty, .c-page-header__actions:empty { display: none; }
    .c-page-header__actions .c-btn--primary { display: inline-flex; align-items: center; height: var(--control-md); padding: 0 var(--space-3); border: var(--stroke-1) solid var(--accent); border-radius: var(--radius-md); font-weight: 500; white-space: nowrap; text-decoration: none; background: var(--accent); color: var(--text-on-accent); }
    .c-page-header__actions .c-btn--primary:hover { background: var(--accent-hover); border-color: var(--accent-hover); }
    @media print {
      .c-page-header { border-bottom-color: var(--text-strong); padding-bottom: var(--space-3); }
      .c-page-header__actions { display: none; }
    }
  `,
})
export class PageHeader {
  /** The words of the `h1`: the name of the page or of the item, nothing else. */
  readonly heading = input.required<string>();
}
