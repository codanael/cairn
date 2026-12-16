import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Feed, Job } from './api';
import { ApiError, ApiService } from './api.service';
import { feedProblems, FeedProblem } from './feed-line';
import { FeedsApi } from './feeds-api';
import { errorText } from './format';
import { Loading } from './ui/loading';
import { Message } from './ui/message';

// "Platform" on the Home of an administrator (UX plan step U15, section 5.1), after the Data care blocks: the jobs that
// failed in the last 24 hours and the feeds late or in error, from the APIs of the pages Jobs and Feeds. The plan also
// names "tenancy switches not yet on" and "people with a role but no grant": no API gives them in one cheap read yet,
// so they are left out (UX plan step U17 builds the Home of the Administration pages).

function failure(e: unknown, what: string): string {
  return errorText(e instanceof ApiError ? e.status : null, what);
}

/** The failed jobs read: the newest ones, enough for a day of a healthy platform. */
export const FAILED_JOBS = 200;

const DAY_MS = 24 * 60 * 60 * 1000;

/** The jobs of the list that failed in the 24 hours before `now` (by the end of their last attempt, else their start). */
export function failedLastDay(jobs: readonly Job[], now: number): Job[] {
  return jobs.filter((j) => {
    const at = Date.parse(j.finished_at ?? j.started_at ?? j.created_at);
    return j.state === 'failed' && Number.isFinite(at) && now - at <= DAY_MS;
  });
}

/** "3 jobs failed in the last 24 hours." The list was full: "At least 200 ...". */
export function failedText(count: number, full: boolean): string {
  if (count === 0) return 'No job failed in the last 24 hours.';
  const head = full ? `At least ${count.toLocaleString('en')} jobs` : count === 1 ? '1 job' : `${count.toLocaleString('en')} jobs`;
  return `${head} failed in the last 24 hours.`;
}

@Component({
  selector: 'app-home-platform',
  imports: [RouterLink, Loading, Message],
  changeDetection: ChangeDetectionStrategy.OnPush,
  styles: `
    .c-home-platform { margin: 0 0 var(--space-3); }
    .c-home-platform h3 { margin: 0 0 var(--space-1); font-size: 14px; }
    .c-home-platform p, .c-home-platform ul { margin: 0; }
  `,
  template: `
    <div class="c-home-platform" id="home-platform-jobs">
      <h3>Jobs</h3>
      @if (jobsError(); as message) {
        <p appMessage kind="error" role="alert">{{ message }}</p>
      } @else if (failed(); as text) {
        <p>{{ text }} <a routerLink="/jobs" [queryParams]="{ state: 'failed' }">Open the failed jobs</a></p>
      } @else {
        <p appLoading>Loading the jobs…</p>
      }
    </div>
    <div class="c-home-platform" id="home-platform-feeds">
      <h3>Vulnerability feeds</h3>
      @if (feedsError(); as message) {
        <p appMessage kind="error" role="alert">{{ message }}</p>
      } @else if (problems(); as list) {
        @if (list.length === 0) {
          <p>Every feed that is on is up to date. <a routerLink="/feeds">Open the feeds</a></p>
        } @else {
          <ul>
            @for (p of list; track p.code) {
              <li>{{ p.label }}: {{ p.why }}</li>
            }
          </ul>
          <p><a routerLink="/feeds">Open the feeds</a></p>
        }
      } @else {
        <p appLoading>Loading the feeds…</p>
      }
    </div>
  `,
})
export class HomePlatform {
  private readonly api = inject(ApiService);
  private readonly feeds = inject(FeedsApi);
  protected readonly failed = signal<string | null>(null);
  protected readonly jobsError = signal<string | null>(null);
  protected readonly problems = signal<FeedProblem[] | null>(null);
  protected readonly feedsError = signal<string | null>(null);

  constructor() {
    this.api.jobs({ state: 'failed', limit: FAILED_JOBS }).then(
      (jobs) => {
        const last = failedLastDay(jobs, Date.now());
        this.failed.set(failedText(last.length, jobs.length >= FAILED_JOBS && last.length === jobs.length));
      },
      (e: unknown) => this.jobsError.set(failure(e, 'The jobs')),
    );
    this.feeds.feeds().then(
      (list: Feed[]) => this.problems.set(feedProblems(list)),
      (e: unknown) => this.feedsError.set(failure(e, 'The state of the feeds')),
    );
  }
}
