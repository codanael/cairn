import { ChangeDetectionStrategy, Component, ViewEncapsulation, input } from '@angular/core';

/**
 * The steps of a task that takes several screens (an import): a numbered line, the step the person is at marked
 * (`aria-current="step"`), the steps before it done. It only shows where the person is; it is not a navigation and
 * has no link. With `current` equal to the number of steps, every step is done.
 *
 * `<ol appSteps [steps]="['Choose the file', 'Check the file', 'Import the rows']" [current]="1"></ol>`
 */
@Component({
  selector: 'ol[appSteps]',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-steps', 'aria-label': 'Steps' },
  template: `
    @for (step of steps(); track $index; let i = $index) {
      <li class="c-steps__step" [class.c-steps__step--done]="i < current()" [attr.aria-current]="i === current() ? 'step' : null">
        <span class="c-steps__number" aria-hidden="true">{{ i + 1 }}</span>
        <span class="c-steps__label">{{ step }}</span>
        @if (i < current()) {
          <span class="u-sr-only"> (done)</span>
        }
      </li>
    }
  `,
  styles: `
    .c-steps { display: flex; flex-wrap: wrap; gap: var(--space-2) var(--space-6); margin: 0 0 var(--space-6); padding: 0; list-style: none; counter-reset: none; }
    .c-steps__step { display: inline-flex; align-items: center; gap: var(--space-2); color: var(--text-muted); font-size: 13px; }
    .c-steps__number { display: inline-flex; align-items: center; justify-content: center; width: 20px; height: 20px; border: var(--stroke-1) solid var(--border-control); border-radius: var(--radius-full); font-size: 12px; font-weight: 600; font-variant-numeric: tabular-nums; }
    .c-steps__step--done .c-steps__number { border-color: var(--text-muted); background: var(--bg-sunken); }
    .c-steps__step[aria-current='step'] { color: var(--text-strong); font-weight: 600; }
    .c-steps__step[aria-current='step'] .c-steps__number { border-color: var(--accent); background: var(--accent); color: var(--text-on-accent); }
    @media print { .c-steps { display: none; } }
  `,
})
export class Steps {
  /** The words of each step, in order: a verb and what it acts on. */
  readonly steps = input.required<readonly string[]>();
  /** The index of the step the person is at, from 0; the number of steps when all are done. */
  readonly current = input(0);
}
