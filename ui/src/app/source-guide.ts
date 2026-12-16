import { Component, effect, inject, input, signal, untracked } from '@angular/core';
import { Title } from '@angular/platform-browser';
import { RouterLink } from '@angular/router';
import { Job, Run, Source } from './api';
import { ApiError, ApiService, Change } from './api.service';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { saveErrorText } from './edit';
import { errorText } from './format';
import { ReconApi } from './recon-api';
import { planText, runStateText } from './run-text';
import { SourceSteps, hasFinishedRun, isCron } from './source-steps';
import { HeldRun, kindText, scheduleName } from './sources';
import { Field, FieldError } from './ui/field';
import { Form, focusFirstError } from './ui/form';
import { FormActions } from './ui/form-actions';
import { whenDrawn } from './ui/later';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Section } from './ui/section';

// The last two steps of "Add a source" (UX plan idea 6, step U16): "Test run" and "Schedule". They use the APIs of
// before: the source (`PATCH /sources/{code}` for its settings), the schedule of a connector source
// (`/jobs/schedules/recon_collect_<code>`) and the runs. The first two steps are the pages of before (the source form,
// the mapping page).

/** The schedule a connector source gets for its test run, and the one offered at the step "Schedule". */
export const DEFAULT_SCHEDULE = '0 2 * * *';

/** The job of a test run, as the page shows it: its state and the error of its last attempt. */
type TestJob = Pick<Job, 'id' | 'state' | 'error'>;

const JOB_STATES: Record<Job['state'], string> = {
  queued: 'in the queue',
  running: 'running',
  done: 'done',
  failed: 'failed',
};

/** The settings of a connector source with this schedule, and its secret name, as `PATCH /sources/{code}` takes them. */
function withSchedule(s: Source, schedule: string): { settings: Record<string, unknown>; secret_name: string | null } {
  return { settings: { ...(s.config?.settings ?? {}), schedule }, secret_name: s.config?.secret_name ?? null };
}

function scheduleOf(s: Source): string | null {
  const value = s.config?.settings?.['schedule'];
  return typeof value === 'string' && value.trim() ? value.trim() : null;
}

/** The step "Test run" (`/sources/:code/test-run`): start the first run of the source, read its plan, approve it. */
@Component({
  selector: 'app-source-test-run',
  imports: [RouterLink, HeldRun, Loading, Message, PageHeader, Section, SourceSteps],
  host: { class: 'c-page--form' },
  styles: `
    .c-guide__actions { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-3); }
  `,
  template: `
    <p class="c-back"><a [routerLink]="['/sources', code()]">← Back to the source</a></p>
    <header appPageHeader [heading]="'Test run of ' + (source()?.label ?? code())"></header>
    <app-source-steps [current]="2" [code]="code()" />
    @if (loadError(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (source(); as s) {
      <p>
        The first run of a new source always waits for your approval: nothing is written until you approve it. So the first run is a test: read what it would
        do, then approve it or cancel it.
      </p>
      @if (s.kind === 'connector' && !s.subject) {
        <p appMessage kind="warning" role="note" id="test-run-subject">
          The worker runs a connector as the client of its source, and this source has no client subject. Give it one in "Roles of its runs":
          <a [routerLink]="['/sources', s.code, 'edit']">edit the source</a>, then come back to this step.
        </p>
      } @else if (s.kind === 'connector' && !s.enabled) {
        <p appMessage kind="warning" role="note" id="test-run-off">
          This source is turned off, so it does not run. Turn it on ("On", in <a [routerLink]="['/sources', s.code, 'edit']">edit the source</a>), then come
          back to this step.
        </p>
      } @else if (s.kind === 'connector') {
        @if (!latest()) {
          @if (job(); as j) {
            <p id="test-run-job" [attr.role]="j.state === 'failed' ? 'alert' : null" [class.error-text]="j.state === 'failed'">
              The job {{ j.id }} of the test run is {{ jobState(j.state) }}.
              @if (j.state === 'failed') {
                {{ j.error ?? 'It gave no error.' }} Fix the source, then start the test run again.
              } @else if (j.state === 'done') {
                It sent no run: see the job on the <a routerLink="/jobs" [queryParams]="{ state: 'all' }">Jobs page</a>.
              }
            </p>
          }
          @if (mayStart()) {
            <p>
              The worker of Cairn reads {{ kind(s) }} and sends its records. To start the run now, Cairn adds the schedule of the source, turned off until
              the step "Schedule".
            </p>
            <p class="c-guide__actions">
              <button type="button" class="primary" [disabled]="busy()" (click)="start(s)">Start the test run</button>
            </p>
          }
        }
      } @else if (s.kind === 'push') {
        <p>
          This source sends its records with the push API: its client opens the run (<code>POST /sources/{{ s.code }}/runs</code>). There is no button for
          it on this page. Once the client has sent its first run, press "Check again".
        </p>
      } @else {
        <p>
          A file source runs when a person imports a file. There is no button for it on this page:
          <a routerLink="/import/file">import a file with other columns</a> and choose this source, then come back here.
        </p>
      }
      @if (notice(); as text) {
        <p appMessage kind="success" role="status">{{ text }}</p>
      }
      @if (actionError(); as text) {
        <p appMessage kind="error" role="alert">{{ text }}</p>
      }
      <section appSection id="test-run">
        <h2>The latest run</h2>
        @if (latest(); as r) {
          <p id="test-run-state">
            Run {{ r.id }}: {{ state(r.state) }}.
            @if (plan(r.counts); as p) {
              Plan: {{ p }}.
            }
            @if (r.message) {
              <span class="error-text">{{ r.message }}</span>
            }
          </p>
          @if (r.state === 'planned') {
            <app-held-run [source]="s.code" [label]="s.label" (changed)="changed($event)" />
          }
          <p><a [routerLink]="['/sync-runs', r.id]">Open the run, with its records</a></p>
        } @else {
          <p class="muted">No run yet.</p>
        }
        <p class="c-guide__actions">
          <button type="button" [disabled]="busy()" (click)="refresh()">Check again</button>
        </p>
      </section>
      <app-source-steps [current]="2" [code]="code()" [next]="true" />
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class SourceTestRun {
  readonly code = input.required<string>();
  private readonly recon = inject(ReconApi);
  private readonly api = inject(ApiService);
  private readonly writer = inject(Author);
  private readonly title = inject(Title);
  protected readonly source = signal<Source | null>(null);
  protected readonly latest = signal<Run | null>(null);
  protected readonly loadError = signal<string | null>(null);
  protected readonly actionError = signal<string | null>(null);
  protected readonly notice = signal<string | null>(null);
  protected readonly busy = signal(false);
  /** The job of the test run: the one this page added, or the latest of the schedule of the source. */
  protected readonly job = signal<TestJob | null>(null);
  /** The id of the job this page added (`POST /jobs/schedules/{name}/run`). */
  private jobId: number | null = null;
  protected readonly kind = kindText;
  protected readonly state = runStateText;
  protected readonly plan = planText;

  protected jobState(state: Job['state']): string {
    return JOB_STATES[state];
  }

  /** No second job while one waits or runs (it would fail: "the source has a run in progress"). */
  protected mayStart(): boolean {
    const j = this.job();
    return j === null || j.state === 'failed' || j.state === 'done';
  }

  constructor() {
    effect(() => {
      const code = this.code();
      untracked(() => void this.load(code));
    });
  }

  protected refresh(): void {
    this.notice.set(null);
    void this.load(this.code());
  }

  /** The run was approved or cancelled on this page: say so, and read it again. */
  protected changed(text: string): void {
    this.notice.set(text);
    void this.load(this.code());
  }

  /** Give the source its schedule, turned off, if it has none; then add a job of the schedule now. */
  protected async start(s: Source): Promise<void> {
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.actionError.set(null);
    this.notice.set(null);
    const change: Change = { actor: this.writer.name(), reason: 'Test run of a new source', ticket: '' };
    const name = scheduleName(s.code);
    try {
      const added = scheduleOf(s) === null;
      if (added) {
        // The database adds the schedule with the setting, turned on (migration 0040, trg_source_config_schedule).
        const saved = await this.recon.updateSource(s.code, { config: withSchedule(s, DEFAULT_SCHEDULE), row_version: s.row_version }, change);
        this.source.set(saved);
      }
      // Decide on the real state of the schedule, not on the setting: a first try may have added it and failed to
      // turn it off. Until a run is done, the schedule stays off, as the page says.
      const latest = this.latest();
      if (added || !hasFinishedRun(latest ? [latest] : [])) {
        const found = (await this.api.schedules()).find((one) => one.name === name);
        if (!found || found.enabled) {
          await this.api.setScheduleEnabled(name, false, change);
        }
      }
      const job = await this.api.runSchedule(name, change);
      this.jobId = job.id;
      this.job.set({ id: job.id, state: job.state, error: job.error });
      this.notice.set('The test run is in the queue of jobs. Once the worker has read the source, press "Check again" to read its plan.');
    } catch (e) {
      this.actionError.set(saveErrorText(e instanceof ApiError ? e.status : null, e instanceof ApiError ? e.message : '', 'The test run'));
    } finally {
      this.busy.set(false);
    }
  }

  private async load(code: string): Promise<void> {
    try {
      const s = await this.recon.source(code);
      this.title.setTitle(`Test run of ${s.label} · Sources · Cairn`);
      const runs = await this.recon.runs({ source: code, limit: 1 });
      this.latest.set(runs.items[0] ?? null);
      if (s.kind === 'connector' && !this.latest()) {
        this.job.set(await this.testJob(s));
      }
      this.source.set(s);
    } catch (e) {
      this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'This source'));
    }
  }

  /** The job of the test run while there is no run: the one added here, else the latest of the schedule; null if none or unread. */
  private async testJob(s: Source): Promise<TestJob | null> {
    try {
      if (this.jobId !== null) {
        const id = this.jobId;
        const found = (await this.api.jobs({ kind: 'recon.collect', limit: 50 })).find((j) => j.id === id);
        if (found) {
          return { id: found.id, state: found.state, error: found.error };
        }
      }
      const last = (await this.api.schedules()).find((one) => one.name === scheduleName(s.code))?.last_job;
      return last ? { id: last.id, state: last.state, error: last.error } : null;
    } catch {
      // The run is what counts: without the job, the page shows the run (or "No run yet.") alone.
      return this.job();
    }
  }
}

/** The step "Schedule" (`/sources/:code/schedule`): when a connector source runs; other sources have no schedule. */
@Component({
  selector: 'app-source-schedule',
  imports: [RouterLink, ChangeFields, Field, FieldError, Form, FormActions, Loading, Message, PageHeader, SourceSteps],
  host: { class: 'c-page--form' },
  template: `
    <p class="c-back"><a [routerLink]="['/sources', code()]">← Back to the source</a></p>
    <header appPageHeader [heading]="'Schedule of ' + (source()?.label ?? code())"></header>
    <app-source-steps [current]="saved() ? 4 : 3" [code]="code()" />
    @if (loadError(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (source(); as s) {
      @if (s.kind === 'connector') {
        <form appForm (submit)="save($event, s)" novalidate aria-label="Schedule">
          @if (failure(); as message) {
            <p appMessage kind="error" role="alert">{{ message }}</p>
          }
          <div appField>
            <label class="c-field__label" for="g-schedule">Schedule <span class="c-field__opt">(cron, UTC)</span></label>
            <input
              id="g-schedule"
              #sh
              class="u-mono"
              aria-required="true"
              [value]="schedule()"
              (input)="schedule.set(sh.value)"
              [attr.aria-invalid]="!!scheduleError()"
              [attr.aria-describedby]="scheduleError() ? 'e-g-schedule' : 'h-g-schedule'"
            />
            <p class="c-field__hint" id="h-g-schedule">Five fields: minute, hour, day, month, day of the week. "0 2 * * *" runs every day at 02:00.</p>
            @if (scheduleError(); as e) {
              <p appFieldError id="e-g-schedule">{{ e }}</p>
            }
          </div>
          <app-change-fields prefix="g" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
          <div appFormActions>
            <button type="submit" class="primary" [disabled]="saving()">Save the schedule and turn it on</button>
          </div>
        </form>
      } @else {
        <p>
          {{
            s.kind === 'push'
              ? 'This source has no schedule: its client sends the records when it runs.'
              : 'This source has no schedule: it runs when a person imports a file.'
          }}
        </p>
      }
      @if (saved()) {
        <p appMessage kind="success" role="status">The schedule is saved and on. The source is ready.</p>
      }
      <p><a class="c-btn" [class.c-btn--primary]="saved() || s.kind !== 'connector'" [routerLink]="['/sources', s.code]">Done: open the source</a></p>
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class SourceSchedule {
  readonly code = input.required<string>();
  private readonly recon = inject(ReconApi);
  private readonly api = inject(ApiService);
  private readonly writer = inject(Author);
  private readonly title = inject(Title);
  protected readonly source = signal<Source | null>(null);
  protected readonly schedule = signal(DEFAULT_SCHEDULE);
  protected readonly scheduleError = signal<string | null>(null);
  protected readonly loadError = signal<string | null>(null);
  protected readonly failure = signal<string | null>(null);
  protected readonly saving = signal(false);
  protected readonly saved = signal(false);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');

  constructor() {
    effect(() => {
      const code = this.code();
      untracked(() => void this.load(code));
    });
  }

  protected async save(event: Event, s: Source): Promise<void> {
    event.preventDefault();
    this.failure.set(null);
    this.scheduleError.set(null);
    const form = event.target as HTMLElement;
    const cron = this.schedule().trim();
    if (!isCron(cron)) {
      this.scheduleError.set('Give a cron expression of 5 fields, for example 0 2 * * *.');
      whenDrawn(() => focusFirstError(form));
      return;
    }
    if (this.saving()) {
      return;
    }
    this.saving.set(true);
    const change: Change = { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
    this.writer.remember(this.author());
    const name = scheduleName(s.code);
    try {
      if (scheduleOf(s) !== cron) {
        this.source.set(await this.recon.updateSource(s.code, { config: withSchedule(s, cron), row_version: s.row_version }, change));
      }
      const found = (await this.api.schedules()).find((one) => one.name === name);
      if (found && !found.enabled) {
        await this.api.setScheduleEnabled(name, true, change);
      }
      this.saved.set(true);
    } catch (e) {
      this.failure.set(saveErrorText(e instanceof ApiError ? e.status : null, e instanceof ApiError ? e.message : '', 'The schedule'));
    } finally {
      this.saving.set(false);
    }
  }

  private async load(code: string): Promise<void> {
    try {
      const s = await this.recon.source(code);
      this.title.setTitle(`Schedule of ${s.label} · Sources · Cairn`);
      this.schedule.set(scheduleOf(s) ?? DEFAULT_SCHEDULE);
      this.source.set(s);
    } catch (e) {
      this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'This source'));
    }
  }
}
