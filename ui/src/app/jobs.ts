import { DatePipe } from '@angular/common';
import { Component, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router } from '@angular/router';
import { Job, Schedule } from './api';
import { ApiError, ApiService } from './api.service';
import { Auth } from './auth';
import { Author } from './author';
import { errorText } from './format';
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
export function stateText(job: { state: Job['state']; error: string | null; attempts?: number }): string {
  if (job.state === 'queued' && (job.attempts ?? 0) > 0 && job.error) {
    return 'Waiting to retry';
  }
  return STATES.find((s) => s.value === job.state)?.label ?? job.state;
}

/** Schedules (turn on or off, run now) and the most recent jobs, with their state and error. Times are in UTC, as cron. */
@Component({
  selector: 'app-jobs',
  imports: [DatePipe, Loading, Message, PageHeader, Section, Table, TableScroll, TableToolbar],
  host: { class: 'c-page--list' },
  styles: `
    .c-jobs__actions { display: flex; gap: var(--space-2); }
    .c-jobs__actions button { padding: 1px var(--space-2); }
    .c-jobs__name { display: block; }
    .c-jobs .filters { margin-bottom: 0; }
    /* The name and its description wrap, so the actions stay in view at 1280 px. */
    .c-table th.is-wrap { white-space: normal; min-width: 24ch; }
  `,
  template: `
    <header appPageHeader heading="Jobs"></header>

    @if (notice(); as text) {
      <p appMessage kind="success" role="status">{{ text }}</p>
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
          <select #st (change)="filter({ state: st.value || null })">
            <option value="" [selected]="!stateFilter()">All states</option>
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
      <div appTableToolbar [density]="(jobs()?.length ?? 0) > 0">
        <p class="c-table-toolbar__count" aria-live="polite">
          @if (jobs(); as list) {
            @if (list.length === 0) {
              No jobs match.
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
                    <td [class.field-error]="j.state === 'failed'">{{ state(j) }}</td>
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
  protected readonly stateFilter = signal('');
  protected readonly kindFilter = signal('');
  protected readonly notice = signal<string | null>(null);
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
      const state = params.get('state') ?? '';
      this.stateFilter.set(STATES.some((s) => s.value === state) ? state : '');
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
      const jobs = await this.api.jobs({
        state: (this.stateFilter() || undefined) as Job['state'] | undefined,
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
      return `Job ${job.id} (${s.name}) will start shortly.`;
    }, s.name);
  }

  private async act(change: () => Promise<string>, name: string): Promise<void> {
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.notice.set(null);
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
