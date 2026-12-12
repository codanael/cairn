import { ChangeDetectionStrategy, Component, Directive, ViewEncapsulation, computed, inject, input } from '@angular/core';
import { Icon } from './icon';
import { circleAlert } from './icons/circle-alert';

/**
 * The error of a field, under it (docs/design-system/components/Field): the icon, then the words. It keeps the class
 * `field-error`, as pages and tests find errors by it. Give it the `id` the control names in `aria-describedby`.
 *
 * `<p appFieldError id="e-name">Name is required.</p>`
 */
@Component({
  selector: 'p[appFieldError]',
  imports: [Icon],
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-field__error field-error' },
  template: '<app-icon [icon]="icon" size="sm" /><span><ng-content /></span>',
  styles: `
    .c-field__error { display: flex; gap: var(--space-1); align-items: flex-start; margin: 0; font-size: 13px; line-height: 18px; color: var(--error-text); }
    .c-field__error > app-icon { display: flex; margin-top: 2px; color: var(--error-fill); }
  `,
})
export class FieldError {
  protected readonly icon = circleAlert;
}

/**
 * One field of a form (docs/design-system/components/Field): the label above the control, the hint and the error
 * below it. The page keeps its own native control (`input`, `select`, `textarea`) with its `id`, and marks it
 * `appControl`: it then gets `aria-invalid`, `aria-required` and `aria-describedby` (error, hint, then the ids the
 * page adds) from the field. The required mark `*` is beside the label, not in it, so the name of the control stays
 * the words of the label. A field with `value` set is read only: the value is text, not a disabled control.
 *
 * ```html
 * <div appField label="Name" for="f-name" [required]="true" [error]="errors()['name']" errorId="e-name">
 *   <input id="f-name" appControl />
 * </div>
 * ```
 */
@Component({
  selector: 'div[appField]',
  imports: [FieldError],
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'field c-field' },
  template: `
    @if (label(); as text) {
      <div class="c-field__head">
        @if (readOnly()) {
          <span class="c-field__label label">{{ text }}</span>
        } @else {
          <label class="c-field__label" [for]="for()">{{ text }}@if (optional()) {<span class="c-field__opt"> (optional)</span>}</label>
        }
        @if (required()) {
          <span class="c-field__req" aria-hidden="true">*</span>
        }
      </div>
    }
    @if (readOnly()) {
      <p class="c-field__value value" [class.c-field__value--empty]="!value()">{{ value() || 'Not set' }}</p>
    }
    <ng-content />
    @if (hint(); as text) {
      <p class="c-field__hint hint" [id]="hintRef()">{{ text }}</p>
    }
    @if (error(); as text) {
      <p appFieldError [id]="errorRef()">{{ text }}</p>
    }
  `,
  styles: `
    .c-field { display: grid; gap: 6px; align-content: start; min-width: 0; }
    .c-field__head { display: flex; gap: 2px; align-items: baseline; }
    .c-field__label { font-weight: 600; color: var(--text-strong); }
    .c-field__opt { font-weight: 400; color: var(--text-muted); }
    .c-field__req { color: var(--text-strong); }
    .c-field__hint { margin: 0; font-size: 12px; line-height: 16px; color: var(--text-muted); }
    .c-field__value { margin: 0; padding: 6px 0; overflow-wrap: anywhere; }
    .c-field__value--empty { color: var(--text-muted); }
    .c-field > input:not([type=checkbox], [type=radio]), .c-field > select, .c-field > textarea { box-sizing: border-box; width: 100%; min-width: 0; }
    .c-field [aria-invalid=true] { box-shadow: inset 0 0 0 1px var(--error-fill); }
    .c-check { display: grid; grid-template-columns: 16px minmax(0, 1fr); gap: 2px var(--space-2); align-items: start; cursor: pointer; }
    .c-check > input { min-width: 0; width: 16px; height: 16px; margin: 2px 0 0; padding: 0; }
    .c-choices { display: grid; gap: var(--space-2); min-width: 0; border: 0; padding: 0; margin: 0; }
    .c-choices > legend { padding: 0; margin-bottom: var(--space-2); font-weight: 600; color: var(--text-strong); }
  `,
})
export class Field {
  /** The words of the label. Without them, the page writes its own label. */
  readonly label = input<string | null>(null);
  /** The `id` of the control. */
  readonly for = input('');
  /** The control may not stay empty: a mark beside the label, and `aria-required` on the control. */
  readonly required = input(false);
  /** Adds "(optional)" to the label, as the forms of Cairn say. */
  readonly optional = input(false);
  /** What the label cannot say (a format, a consequence), under the control. */
  readonly hint = input<string | null | undefined>(null);
  readonly hintId = input<string | null>(null);
  /** What is wrong with the value, under the control: the control is then `aria-invalid`. */
  readonly error = input<string | null | undefined>(null);
  readonly errorId = input<string | null>(null);
  /** A value people cannot change here, shown as text; `undefined` for a field with a control. */
  readonly value = input<string | null | undefined>(undefined);

  protected readonly readOnly = computed(() => this.value() !== undefined);
  protected readonly hintRef = computed(() => this.hintId() ?? `${this.for()}-hint`);
  protected readonly errorRef = computed(() => this.errorId() ?? `${this.for()}-error`);

  /** The ids for `aria-describedby` of the control: the error, the hint, then `more`; null when none. */
  describedBy(more: string | null = null): string | null {
    const ids = [this.error() ? this.errorRef() : '', this.hint() ? this.hintRef() : '', more ?? ''].filter((id) => id);
    return ids.length > 0 ? ids.join(' ') : null;
  }

  invalid(): boolean {
    return !!this.error();
  }
}

/**
 * The native control of a field (`div[appField]`): it takes its `aria-invalid`, `aria-required` and
 * `aria-describedby` from the field. `[appControl]="ids"` adds ids of the page to `aria-describedby`.
 */
@Directive({
  selector: 'input[appControl], select[appControl], textarea[appControl]',
  host: {
    '[attr.aria-invalid]': "field.invalid() ? 'true' : null",
    '[attr.aria-required]': "field.required() ? 'true' : null",
    '[attr.aria-describedby]': 'field.describedBy(appControl() || null)',
  },
})
export class FieldControl {
  protected readonly field = inject(Field);
  /** More ids for `aria-describedby`, after the error and the hint. */
  readonly appControl = input<string | null | ''>('');
}
