import { Component, inject, input, model } from '@angular/core';
import { Auth } from './auth';

/**
 * Who makes a change and why: the fields every form that changes data ends with. With sign-in on, the API takes the
 * name from the token, so the name is not asked.
 */
@Component({
  selector: 'app-change-fields',
  template: `
    @if (auth.mode() === 'open') {
      <div class="field">
        <label [for]="prefix() + '-author'">Your name <span class="muted">(optional)</span></label>
        <input [id]="prefix() + '-author'" #au autocomplete="name" [value]="author()" (input)="author.set(au.value)" />
      </div>
    }
    <div class="field">
      <label [for]="prefix() + '-reason'">Reason <span class="muted">(optional)</span></label>
      <input [id]="prefix() + '-reason'" #rs [value]="reason()" (input)="reason.set(rs.value)" />
    </div>
    <div class="field">
      <label [for]="prefix() + '-ticket'">Ticket <span class="muted">(optional)</span></label>
      <input [id]="prefix() + '-ticket'" #tk [value]="ticket()" (input)="ticket.set(tk.value)" />
    </div>
  `,
})
export class ChangeFields {
  protected readonly auth = inject(Auth);
  /** Makes the field ids unique on the page. */
  readonly prefix = input.required<string>();
  readonly author = model('');
  readonly reason = model('');
  readonly ticket = model('');
}
