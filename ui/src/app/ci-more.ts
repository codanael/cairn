import { Component, input, output } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Menu, MenuItem } from './ui/menu';

/**
 * The "More" menu of the item page (UX plan, idea 5): the actions after Edit. Copy, Save as template, See at a date,
 * Print, then Delete last, after a line. The page says which actions the person may use; the others are not drawn.
 * The page loads this file on first use (`@defer`), so the first download does not grow.
 */
@Component({
  selector: 'app-ci-more',
  imports: [RouterLink, Menu, MenuItem],
  template: `
    <app-menu id="ci-more" label="More">
      @if (mayCopy()) {
        <a appMenuItem id="copy-ci" [routerLink]="['/cis', ciId(), 'copy']">Copy</a>
      }
      @if (mayTemplate()) {
        <a appMenuItem routerLink="/templates/new" [queryParams]="{ from: ciId() }">Save as template</a>
      }
      <a appMenuItem id="at-date-ci" [routerLink]="['/cis', ciId(), 'at']">See at a date</a>
      <button appMenuItem type="button" id="print-ci" (click)="print.emit()">Print</button>
      @if (mayDelete()) {
        <hr class="c-menu__line" />
        <button appMenuItem [danger]="true" type="button" id="delete-ci" (click)="remove.emit()">Delete</button>
      }
    </app-menu>
  `,
})
export class CiMore {
  readonly ciId = input.required<string>();
  readonly mayCopy = input(false);
  readonly mayTemplate = input(false);
  readonly mayDelete = input(false);
  readonly print = output<void>();
  /** Delete was chosen: the page asks to confirm. */
  readonly remove = output<void>();
}
