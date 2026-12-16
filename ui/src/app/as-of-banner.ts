import { DatePipe } from '@angular/common';
import { Component, computed, input, output } from '@angular/core';
import { atDate } from './at-time';
import { Banner } from './ui/banner';

/**
 * The banner of a list of items as they were on a past date (ADR 0057): the date and time, and "Back to today". The
 * search page and the item list (UX plan step U10) use it.
 *
 * `<app-as-of-banner bannerId="s-as-of" [at]="at" (today)="backToToday()" />`
 */
@Component({
  selector: 'app-as-of-banner',
  imports: [Banner, DatePipe],
  template: `
    <!-- The state of the whole page: the results are the items as they were then (docs/design-system/components/Banner). -->
    <div appBanner kind="past" [id]="bannerId()">
      <strong>The CMDB as it was on {{ time() | date: 'd MMMM y' }} at {{ time() | date: 'HH:mm:ss' }} ({{ time() | date: 'ZZZZ' }}).</strong>
      <button bannerAction type="button" (click)="today.emit()">Back to today</button>
    </div>
  `,
})
export class AsOfBanner {
  /** The id of the banner. */
  readonly bannerId = input.required<string>();
  /** The `at` of the list. */
  readonly at = input.required<string>();
  /** "Back to today" was pressed. */
  readonly today = output();

  protected readonly time = computed(() => atDate(this.at()));
}
