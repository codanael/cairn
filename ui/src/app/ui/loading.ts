import { ChangeDetectionStrategy, Component, ViewEncapsulation } from '@angular/core';

/**
 * Something is loading (docs/design-system/components/Loading): a spinner and words that say what. It shows only
 * when the load lasts longer than 300 ms (`--delay-loading`): a fast load shows nothing, so the page does not
 * flicker. Until then it is hidden, also from screen readers. It keeps `role="status"`.
 *
 * `<p appLoading>Loading…</p>`
 */
@Component({
  selector: 'p[appLoading], div[appLoading]',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-loading c-delayed', role: 'status' },
  template: `<span class="c-spinner" aria-hidden="true"></span><ng-content />`,
  styles: `
    @keyframes c-reveal { from { visibility: hidden; } to { visibility: visible; } }
    .c-delayed { animation: c-reveal 0s linear var(--delay-loading) both; }
    .c-loading.c-delayed { margin: 0; padding: var(--space-4) 0; }
  `,
})
export class Loading {}
