import { NgTemplateOutlet } from '@angular/common';
import { Component, ViewEncapsulation, inject, input, model } from '@angular/core';
import { Auth } from './auth';
import { Field, FieldControl } from './ui/field';

/**
 * Who makes a change and why: the fields every form that changes data ends with. With sign-in on, the API takes the
 * name from the token, so the name is not asked. With `section`, they are a section of the form named "About this
 * change" (`fieldset` and `legend`), as on the forms moved to the design system.
 */
@Component({
  selector: 'app-change-fields',
  imports: [NgTemplateOutlet, Field, FieldControl],
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-change-fields' },
  styles: `.c-form .c-change-fields { display: grid; gap: var(--space-4); min-width: 0; }`,
  template: `
    @if (section()) {
      <fieldset class="c-form__section">
        <legend>About this change</legend>
        <ng-container *ngTemplateOutlet="fields" />
      </fieldset>
    } @else {
      <ng-container *ngTemplateOutlet="fields" />
    }
    <ng-template #fields>
      @if (reasonRequired() && !section()) {
        <p class="c-form__note muted">Fields marked * are required.</p>
      }
      @if (auth.mode() === 'open') {
        <div appField label="Your name" [optional]="true" [for]="prefix() + '-author'">
          <input [id]="prefix() + '-author'" appControl #au autocomplete="name" [value]="author()" (input)="author.set(au.value)" />
        </div>
      }
      <div appField label="Reason" [optional]="!reasonRequired()" [required]="reasonRequired()" [for]="prefix() + '-reason'"
        [error]="reasonError()" [errorId]="prefix() + '-reason-err'">
        <input [id]="prefix() + '-reason'" appControl #rs [value]="reason()" (input)="reason.set(rs.value)" [required]="reasonRequired()" />
      </div>
      <div appField label="Ticket" [optional]="true" [for]="prefix() + '-ticket'">
        <input [id]="prefix() + '-ticket'" appControl #tk [value]="ticket()" (input)="ticket.set(tk.value)" />
      </div>
    </ng-template>
  `,
})
export class ChangeFields {
  protected readonly auth = inject(Auth);
  /** Makes the field ids unique on the page. */
  readonly prefix = input.required<string>();
  /** The change needs a reason (a bulk change): the label does not say "optional". */
  readonly reasonRequired = input(false);
  /** A message under the reason, when it is missing. */
  readonly reasonError = input<string | null>(null);
  /** Shown as the section "About this change" of a form. */
  readonly section = input(false);
  readonly author = model('');
  readonly reason = model('');
  readonly ticket = model('');
}
