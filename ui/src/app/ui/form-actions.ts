import { ChangeDetectionStrategy, Component, ViewEncapsulation, input } from '@angular/core';

/**
 * The buttons at the end of a form (docs/design-system/components/Field): the primary one first (Save, Create),
 * then Cancel. With `sticky`, the bar stays at the bottom of the window while the form is longer than the window, so
 * Save is always in view; the page then keeps a focused field above the bar (WCAG 2.4.11). The bar does not print.
 *
 * `<div appFormActions [sticky]="true"><button type="submit" class="primary">Save</button><a href="…">Cancel</a></div>`
 */
@Component({
  selector: 'div[appFormActions]',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-form__actions', '[class.c-form__actions--sticky]': 'sticky()' },
  template: '<ng-content />',
  styles: `
    .c-form__actions { display: flex; flex-wrap: wrap; gap: var(--space-2) var(--space-4); align-items: center; }
    .c-form__actions--sticky { position: sticky; bottom: 0; z-index: var(--z-sticky); padding: var(--space-3) 0; border-top: var(--stroke-1) solid var(--border); background: var(--bg-surface); }
    html:has(.c-form__actions--sticky) { scroll-padding-bottom: calc(var(--control-md) + 2 * var(--space-3) + var(--space-2)); }
    @media print { .c-form__actions { display: none; } }
  `,
})
export class FormActions {
  /** The bar stays in view at the bottom of the window (a form page, not a small form inside a page). */
  readonly sticky = input(false);
}
