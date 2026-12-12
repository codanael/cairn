import { ChangeDetectionStrategy, Component, ViewEncapsulation } from '@angular/core';

/**
 * A form (docs/design-system/components/Field): one column, left aligned, at most 720 px, labels above the fields.
 * The page keeps its own `form` (its name, `(submit)` and `novalidate`). Inside, a long form has sections:
 * `class="c-form__section"` on a `fieldset` with a `legend`, or on a `div` with an `h2`. `c-form__row` puts two
 * short fields side by side; `c-form__note` is a quiet line ("Fields marked * are required.").
 *
 * ```html
 * <form appForm (submit)="save($event)" novalidate>
 *   <div class="c-form__section"><h2>Attributes</h2>…fields…</div>
 *   <div appFormActions [sticky]="true">…</div>
 * </form>
 * ```
 */
@Component({
  selector: 'form[appForm]',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-form' },
  template: '<ng-content />',
  styles: `
    .c-form { display: grid; gap: var(--space-4); max-width: var(--content-form); min-width: 0; }
    .c-form > * { min-width: 0; }
    .c-form > .message, .c-form > .c-message { margin: 0; }
    .c-form__section { display: grid; gap: var(--space-4); min-width: 0; border: 0; padding: 0; margin: 0; }
    .c-form > .c-form__section ~ .c-form__section { margin-top: var(--space-4); }
    .c-form__section > h2, .c-form__section > legend { margin: 0; padding: 0 0 var(--space-1); font-size: 16px; line-height: 24px; font-weight: 600; color: var(--text-strong); }
    .c-form__section > legend { margin-bottom: var(--space-4); }
    .c-form__section > h2 ~ p, .c-form__section > legend ~ p { margin: 0; }
    .c-form__row { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: var(--space-4); }
    .c-form__note { margin: 0; font-size: 13px; color: var(--text-muted); }
  `,
})
export class Form {}
