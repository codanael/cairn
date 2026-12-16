import { DatePipe } from '@angular/common';
import { Component, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, ParamMap, Router, RouterLink } from '@angular/router';
import { Job, Schedule } from './api';
import { ApiError, ApiService } from './api.service';
import { Auth } from './auth';
import { Author } from './author';
import { errorText } from './format';
import { profilesOf } from './profile';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Section } from './ui/section';
import { Table, TableScroll } from './ui/table';
import { TableToolbar } from './ui/table-toolbar';

const STATES: { value: Job['state']; label: string }[] = [
  { value: 'queued', label: 'Waiting' },
  { value: 'running', label: 'Running' },
  { value: 'done', label: 'Done' },
  { value: 'failed', label: 'Failed' },
];
const LIMIT = 50;

/** The filter "failed or late" of the address (`?state=attention`). */
export const ATTENTION = 'attention';

/** The choice of the filter State: one state, every job (`all`), or the jobs that failed or are late. */
export type JobStateFilter = Job['state'] | 'all' | typeof ATTENTION;

/**
 * The State of the address. Without it, the default of the person (`fallback`): "Failed or late" for an administrator
 * and Data care (UX plan step U17), every job for the others. `?state=all` and `?state=attention` say it.
 */
export function jobStateOf(params: ParamMap, fallback: 'all' | typeof ATTENTION = 'all'): JobStateFilter {
  const state = params.get('state') ?? '';
  return state === 'all' || state === ATTENTION || STATES.some((s) => s.value === state) ? (state as JobStateFilter) : fallback;
}

/** The default of the filter State: the jobs that failed or are late for an administrator and Data care. */
export function defaultJobState(profiles: readonly string[]): 'all' | typeof ATTENTION {
  return profiles.includes('administrator') || profiles.includes('data-care') ? ATTENTION : 'all';
}

/** How often a schedule runs, in words. Cron expressions are kept as typed: the people who read them know them. */
export function describeRuns(s: Pick<Schedule, 'cron' | 'interval_seconds'>): string {
  if (s.cron) {
    return `${s.cron} (cron, UTC)`;
  }
  const seconds = s.interval_seconds ?? 0;
  for (const [unit, size] of [
    ['day', 86400],
    ['hour', 3600],
    ['minute', 60],
  ] as const) {
    if (seconds >= size && seconds % size === 0) {
      const n = seconds / size;
      return n === 1 ? `Every ${unit}` : `Every ${n} ${unit}s`;
    }
  }
  return `Every ${seconds} seconds`;
}

/** The state of a job in words. A job waiting after a failed attempt says so. */
export function stateText(job: { state: Job['state']; error: string | null; attempts?: number; late?: boolean }): string {
  const text = job.state === 'queued' && (job.attempts ?? 0) > 0 && job.error ? 'Waiting to retry' : (STATES.find((s) => s.value === job.state)?.label ?? job.state);
  return job.late ? `${text}, late` : text;
}

/** Schedules (turn on or off, run now) and the most recent jobs, with their state and error. Times are in UTC, as cron. */
@Component({
  selector: 'app-jobs',
  imports: [DatePipe, RouterLink, Loading, Message, PageHeader, Section, Table, TableScroll, TableToolbar],
  host: { class: 'c-page--list' },
  styles: `
    .c-jobs__actions { display: flex; gap: var(--space-2); }
    .c-jobs__actions button { padding: 1px var(--space-2); }
    .c-jobs__name { display: block; }
    .c-jobs .filters { margin-bottom: 0; }
    .c-jobs__switch { margin: var(--space-2) 0 0; }
    @media print { .c-jobs__switch { display: none; } }
    /* The name and its description wrap, so the actions stay in view at 1280 px. */
    .c-table th.is-wrap { white-space: normal; min-width: 24ch; }
  `,
  template: `
    <header appPageHeader heading="Jobs"></header>

    @if (notice(); as text) {
      <p appMessage kind="success" role="status">
        {{ text }}
        @if (noticeHidden() && stateFilter() !== 'all') {
          It is not in this list of jobs.
          <a routerLink="/jobs" [queryParams]="{ state: 'all', kind: null }" id="notice-all-jobs-link">Show all jobs</a>
        }
      </p>
    }
    @if (actionError(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    }

    <section appSection id="schedules">
      <h2>Schedules</h2>
      @if (scheduleError(); as message) {
        <p appMessage kind="error" role="alert">{{ message }}</p>
      } @else if (schedules(); as list) {
        @if (list.length === 0) {
          <p class="muted">No schedules.</p>
        } @else {
          <div appTableScroll label="Schedules">
            <table appTable>
              <caption class="visually-hidden">
                Schedules
              </caption>
              <thead>
                <tr>
                  <th scope="col">Name</th>
                  <th scope="col">Runs</th>
                  <th scope="col">On</th>
                  <th scope="col">Next run (UTC)</th>
                  <th scope="col">Last job (UTC)</th>
                  @if (auth.canWrite()) {
                    <th scope="col"><span class="visually-hidden">Actions</span></th>
                  }
                </tr>
              </thead>
              <tbody>
                @for (s of list; track s.name) {
                  <tr>
                    <th scope="row" class="is-wrap">
                      <span class="c-table__primary">{{ s.name }}</span>
                      @if (s.description) {
                        <div class="muted">{{ s.description }}</div>
                      }
                    </th>
                    <td>{{ runs(s) }}</td>
                    <td>{{ s.enabled ? 'On' : 'Off' }}</td>
                    <td>{{ s.enabled && s.next_run_at ? (s.next_run_at | date: 'yyyy-MM-dd HH:mm' : 'UTC') : '—' }}</td>
                    <td>
                      @if (s.last_job; as j) {
                        <span [class.field-error]="j.state === 'failed'">{{ state(j) }}</span>
                        <div class="muted">{{ j.created_at | date: 'yyyy-MM-dd HH:mm' : 'UTC' }}</div>
                      } @else {
                        —
                      }
                    </td>
                    @if (auth.canWrite()) {
                      <td>
                        <div class="c-jobs__actions">
                          <button type="button" [disabled]="busy()" [attr.aria-label]="(s.enabled ? 'Turn off ' : 'Turn on ') + s.name" (click)="toggle(s)">
                            {{ s.enabled ? 'Turn off' : 'Turn on' }}
                          </button>
                          <button type="button" [disabled]="busy()" [attr.aria-label]="'Run ' + s.name + ' now'" (click)="run(s)">Run now</button>
                        </div>
                      </td>
                    }
                  </tr>
                }
              </tbody>
            </table>
          </div>
        }
      } @else {
        <p appLoading>Loading…</p>
      }
    </section>

    <section appSection id="recent-jobs" class="c-jobs">
      <h2>Recent jobs</h2>
      <div class="filters">
        <label>
          State
          <select #st (change)="filter({ state: st.value })">
            <option [value]="attention" [selected]="stateFilter() === attention">Failed or late</option>
            <option value="all" [selected]="stateFilter() === 'all'">All states</option>
            @for (o of states; track o.value) {
              <option [value]="o.value" [selected]="o.value === stateFilter()">{{ o.label }}</option>
            }
          </select>
        </label>
        <label>
          Kind
          <select #kd (change)="filter({ kind: kd.value || null })">
            <option value="" [selected]="!kindFilter()">All kinds</option>
            @for (k of kinds(); track k) {
              <option [value]="k" [selected]="k === kindFilter()">{{ k }}</option>
            }
          </select>
        </label>
      </div>
      @if (stateFilter() === attention) {
        <p class="c-jobs__switch"><a routerLink="/jobs" [queryParams]="{ state: 'all', kind: kindFilter() || null }" id="all-jobs-link">Show all jobs</a></p>
      } @else if (stateFilter() === 'all') {
        <p class="c-jobs__switch"><a routerLink="/jobs" [queryParams]="{ state: attention, kind: kindFilter() || null }" id="attention-jobs-link">Show only the jobs that failed or are late</a></p>
      }
      <div appTableToolbar [density]="(jobs()?.length ?? 0) > 0">
        <p class="c-table-toolbar__count" aria-live="polite">
          @if (jobs(); as list) {
            @if (list.length === 0) {
              {{ stateFilter() === attention ? 'No job failed and no job is late.' : 'No jobs match.' }}
            } @else if (list.length === limit) {
              Only the {{ limit }} most recent jobs are shown.
            } @else {
              {{ list.length === 1 ? '1 job' : list.length + ' jobs' }}
            }
          }
        </p>
        <button type="button" (click)="loadJobs()">Refresh</button>
      </div>
      @if (jobError(); as message) {
        <p appMessage kind="error" role="alert">{{ message }}</p>
      } @else if (jobs(); as list) {
        @if (list.length > 0) {
          <div appTableScroll label="Recent jobs">
            <table appTable>
              <caption class="visually-hidden">
                Recent jobs, newest first
              </caption>
              <thead>
                <tr>
                  <th scope="col" class="is-num">Job</th>
                  <th scope="col">Kind</th>
                  <th scope="col">State</th>
                  <th scope="col">Attempts</th>
                  <th scope="col">Started by</th>
                  <th scope="col">Created (UTC)</th>
                  <th scope="col">Finished (UTC)</th>
                  <th scope="col">Error</th>
                </tr>
              </thead>
              <tbody>
                @for (j of list; track j.id) {
                  <tr>
                    <th scope="row" class="is-num">{{ j.id }}</th>
                    <td>{{ j.kind }}</td>
                    <td [class.field-error]="j.state === 'failed' || j.late">{{ state(j) }}</td>
                    <td>{{ j.attempts }} of {{ j.max_attempts }}</td>
                    <td>{{ j.created_by }}</td>
                    <td>{{ j.created_at | date: 'yyyy-MM-dd HH:mm:ss' : 'UTC' }}</td>
                    <td>{{ j.finished_at ? (j.finished_at | date: 'yyyy-MM-dd HH:mm:ss' : 'UTC') : '—' }}</td>
                    <td class="is-wrap error-text">{{ j.error ?? '' }}</td>
                  </tr>
                }
              </tbody>
            </table>
          </div>
        }
      } @else {
        <p appLoading>Loading…</p>
      }
    </section>
  `,
})
export class Jobs {
  private readonly api = inject(ApiService);
  private readonly author = inject(Author);
  protected readonly auth = inject(Auth);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);

  protected readonly states = STATES;
  protected readonly limit = LIMIT;
  protected readonly schedules = signal<Schedule[] | null>(null);
  protected readonly scheduleError = signal<string | null>(null);
  protected readonly jobs = signal<Job[] | null>(null);
  protected readonly jobError = signal<string | null>(null);
  protected readonly attention = ATTENTION;
  /** The default of the filter State for this person. */
  private readonly fallback = defaultJobState(profilesOf(this.auth.mode(), this.auth.user()?.roles));
  protected readonly stateFilter = signal<JobStateFilter>('all');
  protected readonly kindFilter = signal('');
  protected readonly notice = signal<string | null>(null);
  /** The job of the notice ("Run now") is not in the list of the current filter, e.g. "Failed or late". */
  protected readonly noticeHidden = signal(false);
  protected readonly actionError = signal<string | null>(null);
  protected readonly busy = signal(false);
  /** The kinds of the schedules, and the one in the filter even if no schedule has it. */
  protected readonly kinds = computed(() => {
    const kinds = new Set((this.schedules() ?? []).map((s) => s.kind));
    if (this.kindFilter()) {
      kinds.add(this.kindFilter());
    }
    return [...kinds].sort();
  });
  private latest = 0;

  constructor() {
    void this.loadSchedules();
    this.route.queryParamMap.pipe(takeUntilDestroyed()).subscribe((params) => {
      this.stateFilter.set(jobStateOf(params, this.fallback));
      this.kindFilter.set(params.get('kind') ?? '');
      void this.loadJobs();
    });
  }

  protected runs(s: Schedule): string {
    return describeRuns(s);
  }

  protected readonly state = stateText;

  protected filter(params: Record<string, string | null>): void {
    void this.router.navigate([], { relativeTo: this.route, queryParams: params, queryParamsHandling: 'merge' });
  }

  private async loadSchedules(): Promise<void> {
    try {
      this.schedules.set(await this.api.schedules());
      this.scheduleError.set(null);
    } catch (e) {
      this.scheduleError.set(errorText(e instanceof ApiError ? e.status : null, 'The schedules'));
    }
  }

  protected async loadJobs(): Promise<void> {
    const ticket = ++this.latest;
    try {
      const state = this.stateFilter();
      const jobs = await this.api.jobs({
        ...(state === ATTENTION ? { attention: true } : state !== 'all' ? { state } : {}),
        kind: this.kindFilter() || undefined,
        limit: LIMIT,
      });
      if (ticket === this.latest) {
        this.jobs.set(jobs);
        this.jobError.set(null);
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.jobs.set(null);
        this.jobError.set(errorText(e instanceof ApiError ? e.status : null, 'The list of jobs'));
      }
    }
  }

  protected async toggle(s: Schedule): Promise<void> {
    await this.act(async () => {
      const updated = await this.api.setScheduleEnabled(s.name, !s.enabled, { actor: this.author.name() });
      this.schedules.update((list) => (list ?? []).map((x) => (x.name === updated.name ? updated : x)));
      return updated.enabled ? `${s.name} is on.` : `${s.name} is off. It no longer runs on its own.`;
    }, s.name);
  }

  protected async run(s: Schedule): Promise<void> {
    await this.act(async () => {
      const job = await this.api.runSchedule(s.name, { actor: this.author.name() });
      await Promise.all([this.loadSchedules(), this.loadJobs()]);
      this.noticeHidden.set(!(this.jobs() ?? []).some((j) => j.id === job.id));
      return `Job ${job.id} (${s.name}) will start shortly.`;
    }, s.name);
  }

  private async act(change: () => Promise<string>, name: string): Promise<void> {
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.notice.set(null);
    this.noticeHidden.set(false);
    this.actionError.set(null);
    try {
      this.notice.set(await change());
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      this.actionError.set(
        status === 404
          ? `The schedule ${name} no longer exists.`
          : status === null
            ? `${name} could not be changed: the server cannot be reached.`
            : `${name} could not be changed: the server answered with an error (${status}).`,
      );
    } finally {
      this.busy.set(false);
    }
  }
}
