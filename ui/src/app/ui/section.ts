import { ChangeDetectionStrategy, Component, ViewEncapsulation } from '@angular/core';

/**
 * One section of an item page (docs/design-system/components/DetailLayout): its `h2` first, then its content. The
 * page gives it an `id`, so the section navigation (`section-nav.ts`) links to it. A section is a plain `section`
 * without a name (not a region), so the page keeps its own regions. A section with no `h2` yet (a panel still
 * loading, or one that has nothing to say) takes no room. Sections are apart by space, not by boxes.
 *
 * `<section appSection id="history"><h2>History</h2>…</section>`
 */
@Component({
  selector: 'section[appSection]',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-section' },
  template: '<ng-content />',
  styles: `
    .c-section { display: block; }
    .c-section:not(:has(h2)) { display: none; }
    .c-section + .c-section { margin-top: var(--space-8); }
    .c-section h2 { margin-top: 0; scroll-margin-top: var(--section-nav-height); }
    .c-section h2:focus { outline: none; }
    .c-section h2:focus-visible { outline: var(--stroke-2) solid var(--focus-ring); }
    @media print { .c-section + .c-section { margin-top: var(--space-6); } }
  `,
})
export class Section {}
