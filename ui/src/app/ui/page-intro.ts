import { ChangeDetectionStrategy, Component, ViewEncapsulation, input } from '@angular/core';

/**
 * The short text on top of a set-up page that most teams never change (UX plan step U16): what the page decides, an
 * example, and that line. Under the page header.
 *
 * `<div appPageIntro decides="Which item a record of a source is." example="A server is found by its serial number."></div>`
 */
@Component({
  selector: 'div[appPageIntro]',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-page-intro', role: 'note', 'aria-label': 'About this page' },
  template: `
    <p><strong>What it decides:</strong> {{ decides() }}</p>
    <p><strong>For example:</strong> {{ example() }}</p>
    <p class="c-page-intro__rare">Most teams never change this.</p>
  `,
  styles: `
    .c-page-intro { max-width: 80ch; margin: 0 0 var(--space-6); padding: var(--space-3) var(--space-4); border-left: var(--stroke-2) solid var(--border-control); background: var(--bg-sunken); }
    .c-page-intro > p { margin: 0 0 var(--space-1); }
    .c-page-intro > p:last-child { margin: 0; }
    .c-page-intro__rare { color: var(--text-muted); }
  `,
})
export class PageIntro {
  /** What the page decides, in one sentence. */
  readonly decides = input.required<string>();
  /** One example, in one sentence. */
  readonly example = input.required<string>();
}
