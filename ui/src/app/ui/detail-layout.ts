import { ChangeDetectionStrategy, Component, ViewEncapsulation } from '@angular/core';

/**
 * The two columns of an item page (docs/design-system/components/DetailLayout): the main column with the sections,
 * and the side column (320 px) with the facts people look for first. The side column comes first in the page, so
 * it is first for a screen reader, above the main column below 1024 px and on paper, and on the right on a wide
 * screen.
 *
 * ```html
 * <div appDetailLayout>
 *   <aside class="c-detail__side" aria-label="Key facts">…</aside>
 *   <div class="c-detail__main">…sections…</div>
 * </div>
 * ```
 */
@Component({
  selector: 'div[appDetailLayout]',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-detail' },
  template: '<ng-content />',
  styles: `
    .c-detail { display: grid; grid-template-columns: minmax(0, 1fr) var(--side-column); gap: var(--space-10); align-items: start; }
    .c-detail:not(:has(> .c-detail__side)) { grid-template-columns: minmax(0, 1fr); }
    .c-detail__main { grid-column: 1; grid-row: 1; min-width: 0; }
    .c-detail__side { grid-column: 2; grid-row: 1; min-width: 0; padding-left: var(--space-6); border-left: var(--stroke-1) solid var(--border); }
    .c-detail__side > .c-facts { margin: 0; }
    @media (max-width: 1023px) {
      .c-detail { grid-template-columns: minmax(0, 1fr); gap: var(--space-6); }
      .c-detail__main, .c-detail__side { grid-column: 1; grid-row: auto; }
      .c-detail__side { padding: 0 0 var(--space-6); border-left: 0; border-bottom: var(--stroke-1) solid var(--border); }
    }
    @media (max-width: 1023px), print {
      .c-detail__side > .c-facts--stack { grid-template-columns: minmax(96px, var(--facts-label)) minmax(0, 1fr); gap: var(--space-2) var(--space-4); }
      .c-detail__side > .c-facts--stack > dt { font-size: inherit; line-height: inherit; }
      .c-detail__side > .c-facts--stack > dd + dt { margin-top: 0; }
    }
    @media print {
      .c-detail { display: block; }
      .c-detail__side { padding: 0 0 var(--space-4); margin-bottom: var(--space-6); border: 0; border-bottom: var(--stroke-1) solid var(--border); }
    }
  `,
})
export class DetailLayout {}
