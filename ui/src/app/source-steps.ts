import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Run } from './api';
import { Steps } from './ui/steps';

// "Add a source" (UX plan idea 6, step U16): the same pages as before, in this order, each with the Steps line and a
// "Next" link. A small file: the source form, the mapping page and the pages of the guide (`source-guide.ts`) use it.

/** The steps of "Add a source", in order. */
export const SOURCE_STEPS = ['Source', 'Mapping', 'Test run', 'Schedule'] as const;

/** A 5-field cron expression, as the database checks it (the schedule of a connector source). */
export function isCron(text: string): boolean {
  return /^\S+(\s+\S+){4}$/.test(text.trim());
}

/** True when one of these runs is done: the test run of "Add a source" is behind the source. */
export function hasFinishedRun(runs: readonly Pick<Run, 'state'>[]): boolean {
  return runs.some((r) => r.state === 'done');
}

/** The pages of the steps after the first, under `/sources/:code/`. */
const PAGES = ['', 'mapping', 'test-run', 'schedule'] as const;

/** The address of a step of the guide (1 to 3) for a source: the mapping page is the one of before, in guide mode. */
export function stepLink(code: string, step: 1 | 2 | 3): { path: string[]; query: Record<string, string> } {
  return step === 1 ? { path: ['/sources', code, PAGES[1]], query: { guide: '1' } } : { path: ['/sources', code, PAGES[step]], query: {} };
}

/**
 * The Steps line of "Add a source", and (from the second step) the "Next" link of the step. `<app-source-steps
 * [current]="1" [code]="code" />` draws the line; `[next]="true"` adds the link to the step after.
 */
@Component({
  selector: 'app-source-steps',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, Steps],
  styles: `
    .c-source-steps__next { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-3); margin: var(--space-6) 0 0; }
    @media print { .c-source-steps__next { display: none; } }
  `,
  template: `
    @if (!next()) {
      <ol appSteps [steps]="steps" [current]="current()"></ol>
    } @else if (current() < steps.length - 1) {
      <p class="c-source-steps__next">
        <a class="c-btn c-btn--primary" [routerLink]="link().path" [queryParams]="link().query">Next: {{ steps[current() + 1] }}</a>
        <span class="muted">You can come back to this step later from the page of the source.</span>
      </p>
    }
  `,
})
export class SourceSteps {
  protected readonly steps = SOURCE_STEPS;
  /** The index of the step shown, from 0 (Source) to 3 (Schedule). */
  readonly current = input.required<number>();
  /** The code of the source, once it is added. */
  readonly code = input('');
  /** True: draw the "Next" link instead of the line. */
  readonly next = input(false);

  protected link(): { path: string[]; query: Record<string, string> } {
    const after = Math.min(this.current() + 1, 3) as 1 | 2 | 3;
    return stepLink(this.code(), after);
  }
}
