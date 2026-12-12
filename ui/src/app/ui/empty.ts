import { ChangeDetectionStrategy, Component, ViewEncapsulation, input } from '@angular/core';

/**
 * What is missing, and the one next action (docs/design-system/components/EmptyState): nothing yet, no match for
 * the filters, no access, or good news. An optional title (`h2`), then the content: a sentence and at most one
 * link or button. Never a picture, a joke, or two actions. It sits in the flow of the page, under what it is about.
 *
 * `<div appEmpty heading="No relationships yet"><p class="c-empty__text">…</p><a …>Add a relationship</a></div>`
 */
@Component({
  selector: 'div[appEmpty]',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-empty c-empty--inline', '[class.c-empty--center]': 'center()' },
  template: `
    @if (heading(); as title) {
      <h2 class="c-empty__title">{{ title }}</h2>
    }
    <ng-content />
  `,
  styles: `
    .c-empty--inline { padding: var(--space-4) 0 var(--space-6); }
    .c-empty--center { justify-items: center; text-align: center; margin: 0 auto; }
    .c-empty > * { margin: 0; }
    .c-empty__title { padding: 0; border: 0; font-size: 16px; line-height: 24px; font-weight: 600; color: var(--text-strong); }
  `,
})
export class Empty {
  readonly heading = input<string | null>(null);
  /** Centred, inside a wide area (a panel or a full-width cell). */
  readonly center = input(false);
}
