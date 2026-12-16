import { NgTemplateOutlet } from '@angular/common';
import { ChangeDetectionStrategy, Component, ElementRef, TemplateRef, contentChild, inject, input, model } from '@angular/core';
import { focusWhenDrawn, whenDrawn } from './later';

/**
 * A form of a page that stays closed until asked (UX plan section 5.3): a button "Add a contact" that opens the form
 * in place. Opening moves the focus to the first field; `close()` (after Save, or on Cancel) takes the form away and
 * the focus goes back to the button. The form is an `ng-template`, so it is not drawn while closed.
 *
 * ```
 * <app-open-form #contactForm label="Add a contact" buttonId="contact-add-open">
 *   <ng-template>
 *     <form (submit)="save($event)">… <button type="button" (click)="contactForm.close()">Cancel</button></form>
 *   </ng-template>
 * </app-open-form>
 * ```
 */
@Component({
  selector: 'app-open-form',
  imports: [NgTemplateOutlet],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'c-open-form' },
  template: `
    @if (open()) {
      <ng-container [ngTemplateOutlet]="body()" />
    } @else {
      <p class="actions"><button type="button" [id]="buttonId()" (click)="show()">{{ label() }}</button></p>
    }
  `,
})
export class OpenForm {
  /** The words of the button, the same as the title of the form: "Add a contact". */
  readonly label = input.required<string>();
  /** The id of the button, unique on the page: the focus comes back to it. */
  readonly buttonId = input.required<string>();
  readonly open = model(false);
  protected readonly body = contentChild.required(TemplateRef);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);

  /** Opens the form and moves the focus to its first field. */
  show(): void {
    this.open.set(true);
    whenDrawn(() => this.host.nativeElement.querySelector<HTMLElement>('input:not([type=hidden]), select, textarea, button')?.focus());
  }

  /** Closes the form: the focus goes back to the button. */
  close(): void {
    this.open.set(false);
    focusWhenDrawn(this.buttonId());
  }
}
