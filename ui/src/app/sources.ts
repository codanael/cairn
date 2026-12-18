import { DatePipe, formatDate } from '@angular/common';
import { Component, computed, effect, inject, input, output, signal, untracked } from '@angular/core';
import { Title } from '@angular/platform-browser';
import { Router, RouterLink } from '@angular/router';
import { Run, Schedule, Source, SourceChange, SourceIn, SourcePatch } from './api';
import { ApiError, ApiService } from './api.service';
import { Auth } from './auth';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { saveErrorText } from './edit';
import { errorText } from './format';
import { organizationOptions } from './party';
import { ReconApi } from './recon-api';
import { countsText, mayManageRuns, planText, runActionError, runStateText } from './run-text';
import { mayChangeSources } from './sources-access';
import { DetailLayout } from './ui/detail-layout';
import { Facts } from './ui/facts';
import { Field, FieldError } from './ui/field';
import { Form, focusFirstError } from './ui/form';
import { FormActions } from './ui/form-actions';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Section } from './ui/section';
import { Pill } from './ui/status';
import { Table, TableScroll } from './ui/table';
import { whenDrawn } from './ui/later';
import { SourceSteps, hasFinishedRun, isCron, stepLink } from './source-steps';

// The guard and the check live in a small file, for the routes (see app.routes.ts); kept here for older imports.
export { mayChangeSources, sourceAdmins } from './sources-access';
// The words of runs live in a small file too: the Sync runs pages use them without this page.
export { countsText, mayManageRuns, planText, runActionError, runStateText } from './run-text';

const KINDS: Record<Source['kind'], string> = {
  manual: 'Edits by hand',
  file: 'File',
  push: 'Sends its records',
  connector: 'Connector',
};
const CONNECTORS: Record<string, string> = { ldap: 'Directory (LDAP)', vcenter: 'vCenter', openshift: 'OpenShift' };
const ON_MISSING: Record<Source['on_missing'], string> = {
  nothing: 'Do nothing',
  mark: 'Mark the item as not seen',
  retire: 'Retire the item',
  delete: 'Delete the item',
};
// Never `admin`: a run writes as a normal client (the database refuses it too).
const ROLES = ['importer', 'product-owner', 'operator', 'risk-manager', 'rssi', 'it-manager'] as const;
type Role = (typeof ROLES)[number];
// The limits of a source that may be empty (turned off).
const LIMITS = ['stale_after_hours', 'stop_missing_pct', 'stop_create_pct', 'stop_update_pct', 'stop_min_records_pct'] as const;
type Limit = (typeof LIMITS)[number];

const FIELDS: Record<string, string> = {
  code: 'Code',
  label: 'Name',
  kind: 'Kind',
  connector: 'Connector',
  priority: 'Priority',
  org_id: 'Owner organization',
  subject: 'Client subject',
  roles: 'Roles',
  enabled: 'On',
  on_missing: 'When a record is missing',
  missing_grace_runs: 'Runs before a missing record counts',
  stale_after_hours: 'Not seen for (hours)',
  stop_missing_pct: 'Stop above missing (%)',
  stop_update_pct: 'Stop above updates (%)',
  stop_create_pct: 'Stop above creates (%)',
  stop_min_records_pct: 'Stop below records of the last run (%)',
  first_run_approved: 'First run approved',
  settings: 'Settings',
  secret_name: 'Secret name',
};

export function kindText(s: Pick<Source, 'kind' | 'connector'>): string {
  return s.kind === 'connector' && s.connector ? `${KINDS.connector}: ${CONNECTORS[s.connector] ?? s.connector}` : KINDS[s.kind];
}

/** The name of the schedule of a connector source (`recon_collect_<code>`, a `-` of the code becomes `_`). */
export function scheduleName(code: string): string {
  return 'recon_collect_' + code.replaceAll('-', '_');
}

/** When the source runs next, in words: the time of its schedule, or who starts its runs. */
export function nextRunText(s: Pick<Source, 'kind' | 'enabled'>, schedule: Pick<Schedule, 'enabled' | 'cron' | 'next_run_at'> | undefined): string {
  if (s.kind === 'manual') {
    return '—';
  }
  if (!s.enabled) {
    return 'None: the source is off';
  }
  if (s.kind === 'push') {
    return 'When its client sends';
  }
  if (s.kind === 'file') {
    return 'When a person imports a file';
  }
  if (!schedule) {
    return 'No schedule';
  }
  if (!schedule.enabled) {
    return 'None: the schedule is off';
  }
  return schedule.next_run_at ? formatDate(schedule.next_run_at, 'yyyy-MM-dd HH:mm', 'en-US', 'UTC') : `${schedule.cron ?? ''} (cron)`.trim();
}

const CANCELLABLE: Run['state'][] = ['open', 'loaded', 'matching', 'planned', 'applying', 'held'];

/** A whole number typed in a form, or null when empty; NaN when it is not a whole number from min to max. */
export function wholeNumber(text: string, min: number, max: number): number | null {
  const value = text.trim();
  if (value === '') {
    return null;
  }
  const n = Number(value);
  return Number.isInteger(n) && n >= min && n <= max ? n : NaN;
}

/** JSON with the keys of every object in order: two values with the same keys and values give the same text. */
export function sortedJson(value: unknown): string {
  return JSON.stringify(value, (_key, v: unknown) =>
    v && typeof v === 'object' && !Array.isArray(v) ? Object.fromEntries(Object.entries(v).sort(([a], [b]) => a.localeCompare(b))) : v,
  );
}

/** When a run of the source waits for a person, in words (the first run always waits). */
export function stopText(s: Pick<Source, 'stop_missing_pct' | 'stop_update_pct' | 'stop_create_pct' | 'stop_min_records_pct'>): string {
  const parts = ['the first run', 'a run with no records'];
  if (s.stop_missing_pct !== null) parts.push(`more than ${s.stop_missing_pct}% missing`);
  if (s.stop_create_pct !== null) parts.push(`more than ${s.stop_create_pct}% to create`);
  if (s.stop_update_pct !== null) parts.push(`more than ${s.stop_update_pct}% to update`);
  if (s.stop_min_records_pct !== null) parts.push(`a full run with fewer than ${s.stop_min_records_pct}% of the records of the last one`);
  return `A run waits for approval: ${parts.join('; ')}.`;
}

/** A change of the history in words: "Name: A → B; On: Yes → No". */
export function changeText(change: SourceChange): string {
  const value = (v: unknown) => (v === null ? '—' : v === true ? 'Yes' : v === false ? 'No' : typeof v === 'string' ? v : JSON.stringify(v));
  const parts = Object.entries(change.diff)
    .map(([field, pair]) => {
      const [before, after] = Array.isArray(pair) ? pair : [null, pair];
      const label = FIELDS[field] ?? field;
      return change.op === 'I' ? `${label}: ${value(after)}` : `${label}: ${value(before)} → ${value(after)}`;
    })
    .sort();
  const what = change.kind === 'config' ? 'Settings' : 'Source';
  return `${what} ${change.op === 'I' ? 'added' : 'changed'}. ${parts.join('; ')}`;
}

/**
 * The run of a source that waits for a person, on the list of sources. Its plan is read only when asked for; an
 * administrator or an importer approves or cancels it there.
 */
@Component({
  selector: 'app-held-run',
  imports: [Message],
  styles: `
    .c-held-run__actions { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); margin: var(--space-1) 0; }
    @media print { .c-held-run__actions { display: none; } }
  `,
  template: `
    @if (run(); as r) {
      <div class="held-run">
        <p>Run {{ r.id }}: {{ plan(r.counts) || 'no plan yet' }}</p>
        @if (r.stop_reason) {
          <p class="muted">Why it waits: {{ r.stop_reason }}</p>
        }
        @if (manager()) {
          <p class="c-held-run__actions">
            @if (mayApprove()) {
              <button type="button" [disabled]="busy()" [attr.aria-label]="'Approve run ' + r.id" (click)="approve(r)">Approve</button>
            }
            @if (confirming()) {
              <span>Nothing of run {{ r.id }} is applied.</span>
              <button type="button" [disabled]="busy()" (click)="cancel(r)">Cancel the run</button>
              <button type="button" [disabled]="busy()" (click)="confirming.set(false)">Keep it</button>
            } @else {
              <button type="button" [disabled]="busy()" [attr.aria-label]="'Cancel run ' + r.id" (click)="confirming.set(true)">Cancel</button>
            }
          </p>
        }
      </div>
    } @else {
      <button type="button" class="link" [disabled]="loading()" [attr.aria-label]="'Show the plan of the run of ' + label()" (click)="show()">
        Show the plan
      </button>
    }
    @if (error(); as text) {
      <p appMessage kind="error" role="alert">{{ text }}</p>
    }
  `,
})
export class HeldRun {
  readonly source = input.required<string>();
  readonly label = input.required<string>();
  /** Only an administrator approves the first run of a source. */
  readonly mayApprove = input(true);
  /** The run was approved or cancelled (what happened, in words): the list reads the sources again. */
  readonly changed = output<string>();
  private readonly recon = inject(ReconApi);
  private readonly auth = inject(Auth);
  private readonly writer = inject(Author);
  protected readonly manager = computed(() => mayManageRuns(this.auth));
  protected readonly run = signal<Run | null>(null);
  protected readonly loading = signal(false);
  protected readonly busy = signal(false);
  protected readonly confirming = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly plan = planText;

  protected async show(): Promise<void> {
    this.loading.set(true);
    this.error.set(null);
    try {
      const page = await this.recon.runs({ source: this.source(), state: 'planned', limit: 1 });
      if (page.items.length === 0) {
        this.error.set('This run no longer waits for approval.');
      } else {
        this.run.set(page.items[0]);
      }
    } catch (e) {
      this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The plan of this run'));
    } finally {
      this.loading.set(false);
    }
  }

  protected async approve(r: Run): Promise<void> {
    await this.act(r, async () => {
      await this.recon.approveRun(r.id, { actor: this.writer.name() });
      return `Run ${r.id} is approved: it is planned again and applied.`;
    });
  }

  protected async cancel(r: Run): Promise<void> {
    await this.act(r, async () => {
      await this.recon.cancelRun(r.id, { actor: this.writer.name() });
      return `Run ${r.id} is cancelled.`;
    });
  }

  private async act(r: Run, change: () => Promise<string>): Promise<void> {
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.error.set(null);
    try {
      this.changed.emit(await change());
    } catch (e) {
      this.error.set(runActionError(r.id, e instanceof ApiError ? e.status : null, e instanceof ApiError ? e.message : ''));
    } finally {
      this.busy.set(false);
      this.confirming.set(false);
    }
  }
}

/** The list of sources: where Cairn's data comes from. */
@Component({
  selector: 'app-sources',
  imports: [RouterLink, DatePipe, HeldRun, Loading, Message, PageHeader, Pill, Table],
  host: { class: 'c-page--list' },
  styles: `
    .c-table td.c-sources__wrap, .c-table th.c-sources__wrap { white-space: normal; min-width: 12ch; }
  `,
  template: `
    <header appPageHeader heading="Sources">
      <ng-container ngProjectAs="[pageMeta]">
        <span>Where the data of Cairn comes from: edits by hand, files, and tools that send their records.</span>
      </ng-container>
      <ng-container ngProjectAs="[pageActions]">
        @if (admin()) {
          <a class="c-btn c-btn--primary" routerLink="/sources/new">Add a source</a>
        }
      </ng-container>
    </header>
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (sources(); as list) {
      <table appTable>
        <caption class="visually-hidden">
          Sources, by code
        </caption>
        <thead>
          <tr>
            <th scope="col">Source</th>
            <th scope="col">Kind</th>
            <th scope="col">Last run (UTC)</th>
            <th scope="col">State</th>
            <th scope="col">Next run (UTC)</th>
          </tr>
        </thead>
        <tbody>
          @for (s of list; track s.code) {
            <tr>
              <th scope="row" class="c-sources__wrap">
                <a class="c-table__primary" [routerLink]="['/sources', s.code]">{{ s.label }}</a>
                <div class="muted">{{ s.code }}</div>
                @if (s.organization; as o) {
                  <div class="muted">{{ o.name }}</div>
                }
              </th>
              <td class="c-sources__wrap">{{ kind(s) }}</td>
              <td>
                @if (s.last_run; as r) {
                  {{ r.started_at | date: 'yyyy-MM-dd HH:mm' : 'UTC' }}
                } @else {
                  —
                }
              </td>
              <td class="c-sources__wrap">
                @if (!s.enabled && s.kind !== 'manual') {
                  <div>Off</div>
                }
                @if (s.last_run; as r) {
                  @if (r.state === 'failed') {
                    <span appPill class="field-error">{{ state(r.state) }}</span>
                  } @else {
                    <span>{{ state(r.state) }}</span>
                  }
                  @if (r.state === 'planned') {
                    <app-held-run [source]="s.code" [label]="s.label" [mayApprove]="s.first_run_approved || admin()" (changed)="changed($event)" />
                  }
                } @else if (s.enabled || s.kind === 'manual') {
                  No run yet
                }
                @if (s.silent_since) {
                  <div class="muted">No successful run since {{ s.silent_since | date: 'yyyy-MM-dd HH:mm' : 'UTC' }}</div>
                }
              </td>
              <td class="c-sources__wrap">{{ nextRun(s) }}</td>
            </tr>
          }
        </tbody>
      </table>
    } @else {
      <p appLoading>Loading…</p>
    }
    @if (notice(); as text) {
      <p appMessage kind="success" role="status">{{ text }}</p>
    }
  `,
})
export class Sources {
  private readonly recon = inject(ReconApi);
  private readonly api = inject(ApiService);
  private readonly auth = inject(Auth);
  /** The schedules of the connector sources, by the code of their source (empty when they cannot be read). */
  private readonly schedules = signal<Map<string, Schedule> | null>(null);
  protected readonly admin = computed(() => mayChangeSources(this.auth));
  protected readonly sources = signal<Source[] | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly notice = signal<string | null>(null);
  protected readonly kind = kindText;
  protected readonly state = runStateText;

  constructor() {
    void this.load();
    void this.loadSchedules();
  }

  protected nextRun(s: Source): string {
    const known = this.schedules();
    return known === null && s.kind === 'connector' && s.enabled ? '—' : nextRunText(s, known?.get(s.code));
  }

  /** A run was approved or cancelled: say so, and read the sources again. */
  protected changed(text: string): void {
    this.notice.set(text);
    void this.load();
  }

  private async load(): Promise<void> {
    try {
      this.sources.set(await this.recon.sources());
    } catch (e) {
      this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The sources'));
    }
  }

  /** Only for the column "Next run": when the schedules cannot be read, it shows "—" for a connector source. */
  private async loadSchedules(): Promise<void> {
    try {
      const list = await this.api.schedules();
      const byCode = new Map<string, Schedule>();
      for (const one of list) {
        const code = one.payload['source'];
        if (one.kind === 'recon.collect' && typeof code === 'string') {
          byCode.set(code, one);
        }
      }
      this.schedules.set(byCode);
    } catch {
      this.schedules.set(null);
    }
  }
}

/** One source: its settings, its latest runs and, for administrators, its history. */
@Component({
  selector: 'app-source-detail',
  imports: [RouterLink, DatePipe, DetailLayout, Facts, Loading, Message, PageHeader, Pill, Section, Table, TableScroll],
  host: { class: 'c-page--detail' },
  styles: `
    .c-source__settings { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; }
    .c-source__actions { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); white-space: normal; }
    .c-source .c-table td.c-source__state { white-space: normal; min-width: 20ch; }
    /* A change of the mapping is long JSON with no space: it wraps, so the table stays in its column. */
    .c-source .c-table td.c-source__change { overflow-wrap: anywhere; min-width: 30ch; }
    @media print { .c-source__actions { display: none; } }
  `,
  template: `
    <p class="c-back"><a routerLink="/sources">← All sources</a></p>
    @if (error(); as message) {
      <header appPageHeader heading="Source"></header>
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (source(); as s) {
      <header appPageHeader [heading]="s.label">
        <ng-container ngProjectAs="[pageMeta]">
          <span>{{ kind(s) }}</span>
          @if (s.kind !== 'manual' && !s.enabled) {
            <span>Off</span>
          }
        </ng-container>
        <ng-container ngProjectAs="[pageActions]">
          @if (s.kind !== 'manual') {
            <a [routerLink]="['/sources', s.code, 'mapping']">Mapping and owner rules</a>
          }
          @if (admin() && s.kind === 'connector' && testRunDue()) {
            <a [routerLink]="['/sources', s.code, 'test-run']" id="source-test-run">Test run</a>
          }
          @if (admin() && s.kind !== 'manual') {
            <a class="c-btn c-btn--primary" [routerLink]="['/sources', s.code, 'edit']">Edit</a>
          }
        </ng-container>
      </header>
      <div appDetailLayout class="c-source">
        <aside class="c-detail__side" aria-label="Key facts">
          <dl appFacts [stack]="true">
            <dt>Code</dt>
            <dd class="u-mono">{{ s.code }}</dd>
            <dt>Kind</dt>
            <dd>{{ kind(s) }}</dd>
            @if (s.kind !== 'manual') {
              <dt>Owner organization</dt>
              <dd>{{ s.organization?.name ?? '—' }}</dd>
              <dt>Client subject</dt>
              <dd>{{ s.subject ?? '—' }}</dd>
              <dt>Roles</dt>
              <dd>{{ s.roles.join(', ') || '—' }}</dd>
              <dt>On</dt>
              <dd>{{ s.enabled ? 'Yes' : 'No' }}</dd>
            }
            @if (admin() && s.kind === 'connector' && schedule() !== undefined) {
              <dt>Schedule</dt>
              <dd id="source-schedule">
                {{ scheduleText() }}
                <a [routerLink]="['/sources', s.code, 'schedule']">{{ schedule()?.enabled ? 'Change the schedule' : 'Set the schedule' }}</a>
              </dd>
            }
            <dt>Priority</dt>
            <dd>{{ s.priority }}</dd>
            @if (s.kind !== 'manual') {
              <dt>When a record is missing</dt>
              <dd>{{ onMissing(s) }}, after {{ s.missing_grace_runs }} full runs</dd>
              <dt>Not seen for</dt>
              <dd>{{ s.stale_after_hours === null ? 'Not used' : s.stale_after_hours + ' hours: counts as missing' }}</dd>
              <dt>Safety stop</dt>
              <dd>{{ stopText(s) }}</dd>
              @if (s.silent_since) {
                <dt>Last successful run</dt>
                <dd>No successful run since {{ s.silent_since | date: 'yyyy-MM-dd HH:mm' : 'UTC' }}</dd>
              }
            }
            @if (s.config; as c) {
              <dt>Secret name</dt>
              <dd>{{ c.secret_name ?? '—' }}</dd>
              <dt>Settings</dt>
              <dd>
                <pre class="c-source__settings u-mono">{{ settings(c.settings) }}</pre>
              </dd>
            }
          </dl>
        </aside>
        <div class="c-detail__main">
          @if (s.kind !== 'manual') {
            <section appSection id="source-runs">
              <h2>Runs</h2>
              <p class="see-also"><a routerLink="/sync-runs" [queryParams]="{ source: s.code, state: 'all' }" id="source-all-runs">All runs of this source, with their records</a></p>
              @if (runError(); as message) {
                <p appMessage kind="error" role="alert">{{ message }}</p>
              } @else if (runs(); as list) {
                @if (list.length === 0) {
                  <p class="muted">No runs.</p>
                } @else {
                  <div appTableScroll [label]="'Runs of ' + s.label">
                    <table appTable id="runs">
                      <caption class="visually-hidden">
                        Runs of {{ s.label }}, newest first
                      </caption>
                      <thead>
                        <tr>
                          <th scope="col" class="is-num">Run</th>
                          <th scope="col">State</th>
                          <th scope="col">Started (UTC)</th>
                          <th scope="col">Ended (UTC)</th>
                          <th scope="col">Records</th>
                          <th scope="col">Started by</th>
                          @if (manager()) {
                            <th scope="col"><span class="visually-hidden">Actions</span></th>
                          }
                        </tr>
                      </thead>
                      <tbody>
                        @for (r of list; track r.id) {
                          <tr>
                            <th scope="row" class="is-num">{{ r.id }}</th>
                            <td class="c-source__state">
                              @if (r.state === 'failed') {
                                <span appPill class="field-error">{{ state(r.state) }}</span>
                              } @else {
                                <span>{{ state(r.state) }}</span>
                              }
                              @if (r.stop_reason && (r.state === 'planned' || r.state === 'held')) {
                                <span appPill kind="warning">Safety stop</span>
                              }
                              @if (r.state === 'applying' && r.progress; as p) {
                                <div class="muted">Batch {{ p.done }} of {{ p.total }}</div>
                              }
                              @if (r.stop_reason) {
                                <div class="muted">{{ r.stop_reason }}</div>
                              }
                              @if (r.state === 'planned' && plan(r.counts); as summary) {
                                <div>Plan: {{ summary }}</div>
                              }
                              @if (r.message) {
                                <div class="error-text">{{ r.message }}</div>
                              }
                            </td>
                            <td>{{ r.started_at | date: 'yyyy-MM-dd HH:mm:ss' : 'UTC' }}</td>
                            <td>{{ r.ended_at ? (r.ended_at | date: 'yyyy-MM-dd HH:mm:ss' : 'UTC') : '—' }}</td>
                            <td class="is-wrap">{{ counts(r.received) }}</td>
                            <td>{{ r.started_by }}</td>
                            @if (manager()) {
                              <td>
                                <div class="c-source__actions">
                                  @if (r.state === 'planned' && mayApprove(s)) {
                                    <button type="button" [disabled]="busy()" [attr.aria-label]="'Approve run ' + r.id" (click)="approve(r)">
                                      Approve
                                    </button>
                                  }
                                  @if (cancellable(r)) {
                                    @if (confirming() === r.id) {
                                      <span>Nothing more of run {{ r.id }} is applied.</span>
                                      <button type="button" [disabled]="busy()" (click)="cancel(r)">Cancel the run</button>
                                      <button type="button" [disabled]="busy()" (click)="confirming.set(null)">Keep it</button>
                                    } @else {
                                      <button type="button" [disabled]="busy()" [attr.aria-label]="'Cancel run ' + r.id" (click)="confirming.set(r.id)">
                                        Cancel
                                      </button>
                                    }
                                  }
                                </div>
                              </td>
                            }
                          </tr>
                        }
                      </tbody>
                    </table>
                  </div>
                }
                @if (notice(); as text) {
                  <p appMessage kind="success" role="status">{{ text }}</p>
                }
                @if (actionError(); as text) {
                  <p appMessage kind="error" role="alert">{{ text }}</p>
                }
              } @else {
                <p appLoading>Loading…</p>
              }
            </section>
          }

          @if (admin()) {
            <section appSection id="history">
              <h2>History</h2>
              @if (history(); as list) {
                @if (list.length === 0) {
                  <p class="muted">No changes.</p>
                } @else {
                  <div appTableScroll [label]="'Changes of ' + s.label">
                    <table appTable id="source-history">
                      <caption class="visually-hidden">
                        Changes of {{ s.label }}, newest first
                      </caption>
                      <thead>
                        <tr>
                          <th scope="col">When (UTC)</th>
                          <th scope="col">Who</th>
                          <th scope="col">Change</th>
                          <th scope="col">Reason</th>
                        </tr>
                      </thead>
                      <tbody>
                        @for (h of list; track h.id) {
                          <tr>
                            <td>{{ h.at | date: 'yyyy-MM-dd HH:mm' : 'UTC' }}</td>
                            <td>{{ h.change_set?.actor ?? '—' }}</td>
                            <td class="is-wrap c-source__change">{{ change(h) }}</td>
                            <td class="is-wrap">{{ h.change_set?.reason ?? '' }}</td>
                          </tr>
                        }
                      </tbody>
                    </table>
                  </div>
                }
              }
            </section>
          }
        </div>
      </div>
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class SourceDetail {
  readonly code = input.required<string>();
  private readonly recon = inject(ReconApi);
  private readonly auth = inject(Auth);
  private readonly title = inject(Title);
  protected readonly admin = computed(() => mayChangeSources(this.auth));
  protected readonly source = signal<Source | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly runs = signal<Run[] | null>(null);
  protected readonly runError = signal<string | null>(null);
  protected readonly history = signal<SourceChange[] | null>(null);
  /** The schedule of a connector source, for administrators: null when it has none, undefined when not read. */
  protected readonly schedule = signal<Schedule | null | undefined>(undefined);
  /** A connector source whose runs are read and none is done: the link to the step "Test run" shows. */
  protected readonly testRunDue = computed(() => {
    const list = this.runs();
    return list !== null && !hasFinishedRun(list);
  });
  private readonly api = inject(ApiService);
  private readonly writer = inject(Author);
  /** An administrator or an importer (or everyone with sign-in off) approves and cancels runs; the API checks it. */
  protected readonly manager = computed(() => mayManageRuns(this.auth));
  protected readonly busy = signal(false);
  /** The run whose cancel waits for a second click. */
  protected readonly confirming = signal<number | null>(null);
  protected readonly notice = signal<string | null>(null);
  protected readonly actionError = signal<string | null>(null);
  protected readonly kind = kindText;
  protected readonly state = runStateText;
  protected readonly counts = countsText;
  protected readonly change = changeText;
  protected readonly plan = planText;
  protected readonly stopText = stopText;

  constructor() {
    effect(() => {
      const code = this.code();
      untracked(() => void this.load(code));
    });
  }

  protected onMissing(s: Source): string {
    return ON_MISSING[s.on_missing];
  }

  /** Only an administrator approves the first run of a source. */
  protected mayApprove(s: Source): boolean {
    return s.first_run_approved || this.admin();
  }

  protected cancellable(r: Run): boolean {
    return CANCELLABLE.includes(r.state);
  }

  protected async approve(r: Run): Promise<void> {
    await this.act(r, async () => {
      await this.recon.approveRun(r.id, { actor: this.writer.name() });
      return `Run ${r.id} is approved: it is planned again and applied.`;
    });
  }

  protected async cancel(r: Run): Promise<void> {
    await this.act(r, async () => {
      await this.recon.cancelRun(r.id, { actor: this.writer.name() });
      return `Run ${r.id} is cancelled.`;
    });
  }

  private async act(r: Run, change: () => Promise<string>): Promise<void> {
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.notice.set(null);
    this.actionError.set(null);
    try {
      this.notice.set(await change());
    } catch (e) {
      this.actionError.set(runActionError(r.id, e instanceof ApiError ? e.status : null, e instanceof ApiError ? e.message : ''));
    } finally {
      this.busy.set(false);
      this.confirming.set(null);
    }
    try {
      this.runs.set((await this.recon.runs({ source: this.code(), limit: 20 })).items);
    } catch (e) {
      this.runError.set(errorText(e instanceof ApiError ? e.status : null, 'The runs'));
    }
  }

  protected settings(value: Record<string, unknown> | undefined): string {
    return JSON.stringify(value ?? {}, null, 2);
  }

  /** "Off", "None", or the cron of the schedule and "on". */
  protected scheduleText(): string {
    const found = this.schedule();
    if (!found) {
      return 'None.';
    }
    return found.enabled ? `${found.cron ?? ''} (cron, UTC), on.`.trim() : 'Off.';
  }

  private async loadSchedule(code: string): Promise<void> {
    try {
      this.schedule.set((await this.api.schedules()).find((one) => one.name === scheduleName(code)) ?? null);
    } catch {
      this.schedule.set(undefined);
    }
  }

  private async load(code: string): Promise<void> {
    try {
      const s = await this.recon.source(code);
      this.source.set(s);
      this.title.setTitle(`${s.label} · Sources · Cairn`);
      if (this.admin() && s.kind === 'connector') {
        void this.loadSchedule(code);
      }
    } catch (e) {
      this.error.set(errorText(e instanceof ApiError ? e.status : null, 'This source'));
      return;
    }
    try {
      this.runs.set((await this.recon.runs({ source: code, limit: 20 })).items);
    } catch (e) {
      this.runError.set(errorText(e instanceof ApiError ? e.status : null, 'The runs'));
    }
    if (this.admin()) {
      try {
        this.history.set(await this.recon.sourceHistory(code));
      } catch {
        this.history.set(null);
      }
    }
  }
}

/** Add a source (`/sources/new`) or change one (`/sources/:code/edit`). Administrators only. */
@Component({
  selector: 'app-source-form',
  imports: [RouterLink, ChangeFields, Field, FieldError, Form, FormActions, Loading, Message, PageHeader, SourceSteps],
  host: { class: 'c-page--form' },
  styles: `
    .c-source-fold { border: var(--stroke-1) solid var(--border); border-radius: var(--radius-md); padding: var(--space-3) var(--space-4); }
    .c-source-fold > summary { cursor: pointer; }
    .c-source-fold__title { font-weight: 600; color: var(--text-strong); }
    .c-source-fold__line { display: block; margin: var(--space-1) 0 0; color: var(--text-muted); font-size: 13px; }
    .c-source-fold__body { display: grid; gap: var(--space-4); margin: var(--space-4) 0 0; }
  `,
  template: `
    @if (code(); as c) {
      <p class="c-back"><a [routerLink]="['/sources', c]">← Back to the source</a></p>
      <header appPageHeader [heading]="'Edit ' + (original()?.label ?? 'source')"></header>
    } @else {
      <p class="c-back"><a routerLink="/sources">← All sources</a></p>
      <header appPageHeader heading="New source"></header>
      <app-source-steps [current]="0" />
    }
    @if (loadError(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (ready()) {
      <form appForm (submit)="save($event)" novalidate aria-label="Source">
        @if (failure(); as message) {
          <p appMessage kind="error" role="alert">{{ message }}</p>
        }
        @if (!code()) {
          <div appField>
            <label class="c-field__label" for="s-code">Code</label>
            <input
              id="s-code"
              #cd
              aria-required="true"
              [value]="codeValue()"
              (input)="codeValue.set(cd.value)"
              [attr.aria-invalid]="!!codeError()"
              [attr.aria-describedby]="codeError() ? 'e-s-code' : 'h-s-code'"
            />
            <p class="c-field__hint" id="h-s-code">Lower case letters, digits, - and _. It never changes.</p>
            @if (codeError(); as e) {
              <p appFieldError id="e-s-code">{{ e }}</p>
            }
          </div>
          <div appField>
            <label class="c-field__label" for="s-kind">Kind</label>
            <select id="s-kind" #kd (change)="kindValue.set(asKind(kd.value))">
              @for (k of kinds; track k.value) {
                <option [value]="k.value" [selected]="k.value === kindValue()">{{ k.label }}</option>
              }
            </select>
          </div>
        }
        <div appField>
          <label class="c-field__label" for="s-label">Name</label>
          <input
            id="s-label"
            #lb
            aria-required="true"
            [value]="label()"
            (input)="label.set(lb.value)"
            [attr.aria-invalid]="!!labelError()"
            [attr.aria-describedby]="labelError() ? 'e-s-label' : null"
          />
          @if (labelError(); as e) {
            <p appFieldError id="e-s-label">{{ e }}</p>
          }
        </div>
        @if (kindValue() === 'connector') {
          <div appField>
            <label class="c-field__label" for="s-connector">Connector</label>
            <select id="s-connector" #cn (change)="connector.set(cn.value)">
              @for (k of connectors; track k.value) {
                <option [value]="k.value" [selected]="k.value === connector()">{{ k.label }}</option>
              }
            </select>
          </div>
        }
        <div appField>
          <label class="c-field__label" for="s-org">Owner organization</label>
          <select id="s-org" #og aria-required="true" (change)="organization.set(og.value)" [attr.aria-describedby]="orgError() ? 'e-s-org' : null">
            <option value="" [selected]="!organization()">Choose an organization</option>
            @for (o of organizations(); track o.id) {
              <option [value]="o.id" [selected]="o.id === organization()">{{ o.label }}</option>
            }
          </select>
          @if (orgError(); as e) {
            <p appFieldError id="e-s-org">{{ e }}</p>
          }
        </div>
        @if (kindValue() === 'connector' && code()) {
          <div appField>
            <label class="c-field__label" for="s-schedule">Schedule <span class="c-field__opt">(optional, cron, UTC)</span></label>
            <input
              id="s-schedule"
              #sh
              class="u-mono"
              [value]="schedule()"
              (input)="schedule.set(sh.value)"
              [attr.aria-invalid]="!!scheduleError()"
              [attr.aria-describedby]="scheduleError() ? 'e-s-schedule' : scheduleOff() ? 'h-s-schedule h-s-schedule-off' : 'h-s-schedule'"
            />
            <p class="c-field__hint" id="h-s-schedule">Five fields: minute, hour, day, month, day of the week. "0 2 * * *" runs every day at 02:00. Empty: no schedule.</p>
            @if (scheduleOff()) {
              <p class="c-field__hint" id="h-s-schedule-off">
                The schedule is off: the source does not run on it. Turn it on at the step
                <a [routerLink]="['/sources', code(), 'schedule']">Schedule</a>.
              </p>
            }
            @if (scheduleError(); as e) {
              <p appFieldError id="e-s-schedule">{{ e }}</p>
            }
          </div>
        }
        <div appField>
          <label class="check c-check">
            <input type="checkbox" id="s-enabled" [checked]="enabled()" (change)="enabled.set(!enabled())" />
            On
          </label>
        </div>
        <div appField>
          <label class="c-field__label" for="s-priority">Priority <span class="c-field__opt">(optional, lower wins)</span></label>
          <input id="s-priority" #pr type="number" min="0" max="1000" [value]="priority()" (input)="priority.set(pr.value)" />
        </div>
        @if (kindValue() === 'connector') {
          <div appField>
            <label class="c-field__label" for="s-secret">Secret name <span class="c-field__opt">(optional)</span></label>
            <input id="s-secret" #sc [value]="secretName()" (input)="secretName.set(sc.value)" />
          </div>
          <div appField>
            <label class="c-field__label" for="s-settings">Settings <span class="c-field__opt">(JSON, no password)</span></label>
            <textarea
              id="s-settings"
              #st
              rows="5"
              [value]="settingsText()"
              (input)="settingsText.set(st.value)"
              [attr.aria-invalid]="!!settingsError()"
              [attr.aria-describedby]="settingsError() ? 'e-s-settings' : null"
            ></textarea>
            @if (settingsError(); as e) {
              <p appFieldError id="e-s-settings">{{ e }}</p>
            }
          </div>
        }

        <details class="c-source-fold" id="fold-stop" [open]="openStop()" (toggle)="openStop.set($any($event.target).open)">
          <summary>
            <span class="c-source-fold__title">Safety stop</span>
            <span class="c-source-fold__line">{{ stopDefault() ? 'Defaults' : 'Changed. The defaults' }}: wait above 10% missing, or below 50% of the records of the last run.</span>
            <span class="c-source-fold__line">A run that goes over a limit waits for approval. The first run always waits.</span>
          </summary>
          <div class="c-source-fold__body">
            <p class="c-form__note">Leave a limit empty to turn it off.</p>
            <div appField>
              <label class="c-field__label" for="s-stop-missing">Missing records above (%) <span class="c-field__opt">(optional)</span></label>
              <input
                id="s-stop-missing"
                #smi
                type="number"
                min="0"
                max="100"
                [value]="stopMissing()"
                (input)="stopMissing.set(smi.value)"
                [attr.aria-invalid]="!!numberErrors()['stop-missing']"
                [attr.aria-describedby]="numberErrors()['stop-missing'] ? 'e-s-stop-missing' : null"
              />
              @if (numberErrors()['stop-missing']; as e) {
                <p appFieldError id="e-s-stop-missing">{{ e }}</p>
              }
            </div>
            <div appField>
              <label class="c-field__label" for="s-stop-create">Items to create above (%) <span class="c-field__opt">(optional)</span></label>
              <input
                id="s-stop-create"
                #scr
                type="number"
                min="0"
                max="100"
                [value]="stopCreate()"
                (input)="stopCreate.set(scr.value)"
                [attr.aria-invalid]="!!numberErrors()['stop-create']"
                [attr.aria-describedby]="numberErrors()['stop-create'] ? 'e-s-stop-create' : null"
              />
              @if (numberErrors()['stop-create']; as e) {
                <p appFieldError id="e-s-stop-create">{{ e }}</p>
              }
            </div>
            <div appField>
              <label class="c-field__label" for="s-stop-update">Items to update above (%) <span class="c-field__opt">(optional)</span></label>
              <input
                id="s-stop-update"
                #sup
                type="number"
                min="0"
                max="100"
                [value]="stopUpdate()"
                (input)="stopUpdate.set(sup.value)"
                [attr.aria-invalid]="!!numberErrors()['stop-update']"
                [attr.aria-describedby]="numberErrors()['stop-update'] ? 'e-s-stop-update' : null"
              />
              @if (numberErrors()['stop-update']; as e) {
                <p appFieldError id="e-s-stop-update">{{ e }}</p>
              }
            </div>
            <div appField>
              <label class="c-field__label" for="s-stop-min">Full run below the records of the last one (%) <span class="c-field__opt">(optional)</span></label>
              <input
                id="s-stop-min"
                #smn
                type="number"
                min="0"
                max="100"
                [value]="stopMin()"
                (input)="stopMin.set(smn.value)"
                [attr.aria-invalid]="!!numberErrors()['stop-min']"
                [attr.aria-describedby]="numberErrors()['stop-min'] ? 'e-s-stop-min' : null"
              />
              @if (numberErrors()['stop-min']; as e) {
                <p appFieldError id="e-s-stop-min">{{ e }}</p>
              }
            </div>
          </div>
        </details>

        <details class="c-source-fold" id="fold-missing" [open]="openMissing()" (toggle)="openMissing.set($any($event.target).open)">
          <summary>
            <span class="c-source-fold__title">Missing records</span>
            <span class="c-source-fold__line">{{ missingDefault() ? 'Defaults' : 'Changed. The defaults' }}: mark the item as not seen, after 2 full runs without its record.</span>
            <span class="c-source-fold__line">What happens to an item of this source when the source no longer sends its record.</span>
          </summary>
          <div class="c-source-fold__body">
            <div appField>
              <label class="c-field__label" for="s-missing">When a record is missing</label>
              <select id="s-missing" #ms (change)="onMissing.set(asMissing(ms.value))" aria-describedby="h-s-missing">
                @for (o of missingChoices; track o.value) {
                  <option [value]="o.value" [selected]="o.value === onMissing()">{{ o.label }}</option>
                }
              </select>
              <p class="c-field__hint" id="h-s-missing">For items this source made that no other source sees. Other items only lose the values of this source.</p>
            </div>
            <div appField>
              <label class="c-field__label" for="s-grace">Full runs without the record before it counts <span class="c-field__opt">(1 to 100)</span></label>
              <input
                id="s-grace"
                #gr
                type="number"
                min="1"
                max="100"
                [value]="grace()"
                (input)="grace.set(gr.value)"
                [attr.aria-invalid]="!!numberErrors()['grace']"
                [attr.aria-describedby]="numberErrors()['grace'] ? 'e-s-grace' : null"
              />
              @if (numberErrors()['grace']; as e) {
                <p appFieldError id="e-s-grace">{{ e }}</p>
              }
            </div>
            <div appField>
              <label class="c-field__label" for="s-stale">Hours not seen before it counts <span class="c-field__opt">(optional, for a source that never sends its whole list)</span></label>
              <input
                id="s-stale"
                #sa
                type="number"
                min="1"
                max="87600"
                [value]="stale()"
                (input)="stale.set(sa.value)"
                [attr.aria-invalid]="!!numberErrors()['stale']"
                [attr.aria-describedby]="numberErrors()['stale'] ? 'e-s-stale' : null"
              />
              @if (numberErrors()['stale']; as e) {
                <p appFieldError id="e-s-stale">{{ e }}</p>
              }
            </div>
          </div>
        </details>

        <details class="c-source-fold" id="fold-roles" [open]="openRoles()" (toggle)="openRoles.set($any($event.target).open)">
          <summary>
            <span class="c-source-fold__title">Roles of its runs</span>
            <span class="c-source-fold__line">{{ rolesDefault() ? 'Defaults' : 'Changed. The defaults' }}: the role importer, and no client subject.</span>
            <span class="c-source-fold__line">The rights its runs write with, and the client that sends its records.</span>
          </summary>
          <div class="c-source-fold__body">
            <fieldset class="c-choices">
              <legend>Roles</legend>
              @for (r of roles; track r) {
                <label class="check c-check">
                  <input type="checkbox" [checked]="chosenRoles().has(r)" (change)="toggleRole(r)" />
                  {{ r }}
                </label>
              }
            </fieldset>
            <div appField>
              <label class="c-field__label" for="s-subject">Client subject <span class="c-field__opt">(optional)</span></label>
              <input id="s-subject" #sj [value]="subject()" (input)="subject.set(sj.value)" aria-describedby="h-s-subject" />
              <p class="c-field__hint" id="h-s-subject">The sign-in subject of the client that sends the records of this source.</p>
            </div>
          </div>
        </details>
        <app-change-fields prefix="s" [section]="true" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
        <div appFormActions [sticky]="true">
          <button type="submit" class="primary" [disabled]="saving()">{{ code() ? 'Save' : 'Add the source' }}</button>
          @if (code(); as c) {
            <a [routerLink]="['/sources', c]">Cancel</a>
          } @else {
            <a routerLink="/sources">Cancel</a>
          }
        </div>
        @if (unchanged()) {
          <p appMessage role="status">There are no changes to save.</p>
        }
      </form>
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class SourceForm {
  readonly code = input<string>();

  private readonly recon = inject(ReconApi);
  private readonly api = inject(ApiService);
  private readonly router = inject(Router);
  private readonly writer = inject(Author);

  protected readonly kinds = (['push', 'file', 'connector'] as const).map((value) => ({ value, label: KINDS[value] }));
  protected readonly connectors = Object.entries(CONNECTORS).map(([value, label]) => ({ value, label }));
  protected readonly missingChoices = (Object.keys(ON_MISSING) as Source['on_missing'][]).map((value) => ({ value, label: ON_MISSING[value] }));
  protected readonly roles = ROLES;

  protected readonly original = signal<Source | null>(null);
  protected readonly organizations = signal<{ id: string; label: string }[]>([]);
  protected readonly codeValue = signal('');
  protected readonly kindValue = signal<SourceIn['kind']>('push');
  protected readonly label = signal('');
  protected readonly connector = signal('vcenter');
  protected readonly organization = signal('');
  protected readonly subject = signal('');
  protected readonly chosenRoles = signal(new Set<Role>(['importer']));
  protected readonly enabled = signal(true);
  protected readonly priority = signal('');
  protected readonly onMissing = signal<Source['on_missing']>('mark');
  protected readonly grace = signal('2');
  protected readonly stale = signal('');
  protected readonly stopMissing = signal('10');
  protected readonly stopCreate = signal('');
  protected readonly stopUpdate = signal('');
  protected readonly stopMin = signal('50');
  /** Errors of the number fields, by the id of the field. */
  protected readonly numberErrors = signal<Record<string, string>>({});
  protected readonly secretName = signal('');
  /** The schedule of a connector source (the setting `schedule`), on its edit form; a new source gets it at the last step. */
  protected readonly schedule = signal('');
  protected readonly scheduleError = signal<string | null>(null);
  /** True when the source has a schedule and it is turned off (read from `/jobs/schedules`). */
  protected readonly scheduleOff = signal(false);
  /** The folded groups: open when they hold a value that is not the default (set when the form is read), or an error. */
  protected readonly openStop = signal(false);
  protected readonly openMissing = signal(false);
  protected readonly openRoles = signal(false);
  protected readonly stopDefault = computed(
    () => this.stopMissing().trim() === '10' && this.stopCreate().trim() === '' && this.stopUpdate().trim() === '' && this.stopMin().trim() === '50',
  );
  protected readonly missingDefault = computed(() => this.onMissing() === 'mark' && this.grace().trim() === '2' && this.stale().trim() === '');
  protected readonly rolesDefault = computed(() => {
    const roles = this.chosenRoles();
    return roles.size === 1 && roles.has('importer') && this.subject().trim() === '';
  });
  protected readonly settingsText = signal('{}');
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  protected readonly codeError = signal<string | null>(null);
  protected readonly labelError = signal<string | null>(null);
  protected readonly orgError = signal<string | null>(null);
  protected readonly settingsError = signal<string | null>(null);
  protected readonly failure = signal<string | null>(null);
  protected readonly loadError = signal<string | null>(null);
  protected readonly saving = signal(false);
  protected readonly unchanged = signal(false);
  protected readonly ready = signal(false);

  constructor() {
    effect(() => {
      const code = this.code();
      untracked(() => void this.load(code));
    });
  }

  protected asKind(value: string): SourceIn['kind'] {
    return value === 'file' || value === 'connector' ? value : 'push';
  }

  protected asMissing(value: string): Source['on_missing'] {
    return value in ON_MISSING ? (value as Source['on_missing']) : 'mark';
  }

  protected toggleRole(role: Role): void {
    const next = new Set(this.chosenRoles());
    if (next.has(role)) {
      next.delete(role);
    } else {
      next.add(role);
    }
    this.chosenRoles.set(next);
  }

  private async load(code: string | undefined): Promise<void> {
    try {
      const tree = await this.api.organizationTree(false);
      this.organizations.set(organizationOptions(tree));
      if (code) {
        const s = await this.recon.source(code);
        if (s.kind === 'manual') {
          this.loadError.set('The source of edits by hand cannot be changed.');
          return;
        }
        this.original.set(s);
        this.kindValue.set(s.kind);
        this.label.set(s.label);
        this.connector.set(s.connector ?? 'vcenter');
        this.organization.set(s.organization?.id ?? '');
        this.subject.set(s.subject ?? '');
        this.chosenRoles.set(new Set(s.roles.filter((r): r is Role => (ROLES as readonly string[]).includes(r))));
        this.enabled.set(s.enabled);
        this.priority.set(String(s.priority));
        this.onMissing.set(s.on_missing);
        this.grace.set(String(s.missing_grace_runs));
        this.stale.set(s.stale_after_hours === null ? '' : String(s.stale_after_hours));
        this.stopMissing.set(s.stop_missing_pct === null ? '' : String(s.stop_missing_pct));
        this.stopCreate.set(s.stop_create_pct === null ? '' : String(s.stop_create_pct));
        this.stopUpdate.set(s.stop_update_pct === null ? '' : String(s.stop_update_pct));
        this.stopMin.set(s.stop_min_records_pct === null ? '' : String(s.stop_min_records_pct));
        this.secretName.set(s.config?.secret_name ?? '');
        const { schedule, ...settings } = s.config?.settings ?? {};
        this.schedule.set(typeof schedule === 'string' ? schedule : '');
        this.settingsText.set(JSON.stringify(settings, null, 2));
        if (s.kind === 'connector') {
          void this.loadScheduleOff(s.code);
        }
      }
      this.openStop.set(!this.stopDefault());
      this.openMissing.set(!this.missingDefault());
      this.openRoles.set(!this.rolesDefault());
      this.ready.set(true);
    } catch (e) {
      this.loadError.set(errorText(e instanceof ApiError ? e.status : null, code ? 'This source' : 'The form'));
    }
  }

  /** Only for the hint "The schedule is off": when the schedules cannot be read, the form says nothing. */
  private async loadScheduleOff(code: string): Promise<void> {
    try {
      const found = (await this.api.schedules()).find((one) => one.name === scheduleName(code));
      this.scheduleOff.set(found !== undefined && !found.enabled);
    } catch {
      this.scheduleOff.set(false);
    }
  }

  /** The settings as typed, or null when they are not a JSON object (the error is shown). */
  private settings(): Record<string, unknown> | null {
    try {
      const value: unknown = JSON.parse(this.settingsText().trim() || '{}');
      if (typeof value === 'object' && value !== null && !Array.isArray(value)) {
        return value as Record<string, unknown>;
      }
    } catch {
      // shown below
    }
    this.settingsError.set('Give the settings as a JSON object, e.g. {"url": "https://vcenter.example"}.');
    return null;
  }

  private check(): boolean {
    this.codeError.set(null);
    this.labelError.set(null);
    this.orgError.set(null);
    this.settingsError.set(null);
    this.scheduleError.set(null);
    let ok = true;
    if (!this.code() && !/^[a-z][a-z0-9_-]{1,62}$/.test(this.codeValue().trim())) {
      this.codeError.set('Give a code of 2 to 63 characters: lower case letters, digits, - and _, starting with a letter.');
      ok = false;
    }
    if (!this.label().trim()) {
      this.labelError.set('Give a name.');
      ok = false;
    }
    if (!this.organization()) {
      this.orgError.set('Choose the organization that owns the items of this source.');
      ok = false;
    }
    if (this.kindValue() === 'connector' && this.code() && this.schedule().trim() && !isCron(this.schedule())) {
      this.scheduleError.set('Give a cron expression of 5 fields, for example 0 2 * * *, or leave it empty.');
      ok = false;
    }
    const errors: Record<string, string> = {};
    const grace = wholeNumber(this.grace(), 1, 100);
    if (grace === null || Number.isNaN(grace)) {
      errors['grace'] = 'Give a whole number from 1 to 100.';
    }
    if (Number.isNaN(wholeNumber(this.stale(), 1, 87600))) {
      errors['stale'] = 'Give a whole number of hours from 1 to 87600, or leave it empty.';
    }
    const percents: [string, string][] = [
      ['stop-missing', this.stopMissing()],
      ['stop-create', this.stopCreate()],
      ['stop-update', this.stopUpdate()],
      ['stop-min', this.stopMin()],
    ];
    for (const [id, text] of percents) {
      if (Number.isNaN(wholeNumber(text, 0, 100))) {
        errors[id] = 'Give a whole number from 0 to 100, or leave it empty.';
      }
    }
    this.numberErrors.set(errors);
    // A folded group with an error opens, so the focus can go to its field.
    if (Object.keys(errors).some((id) => id.startsWith('stop-'))) this.openStop.set(true);
    if (errors['grace'] || errors['stale']) this.openMissing.set(true);
    return ok && Object.keys(errors).length === 0;
  }

  /** The settings of missing records and of the safety stop, as typed (check() found them valid). */
  private limits(): Pick<SourceIn, Limit | 'missing_grace_runs'> {
    return {
      missing_grace_runs: wholeNumber(this.grace(), 1, 100) ?? 2,
      stale_after_hours: wholeNumber(this.stale(), 1, 87600),
      stop_missing_pct: wholeNumber(this.stopMissing(), 0, 100),
      stop_create_pct: wholeNumber(this.stopCreate(), 0, 100),
      stop_update_pct: wholeNumber(this.stopUpdate(), 0, 100),
      stop_min_records_pct: wholeNumber(this.stopMin(), 0, 100),
    };
  }

  protected async save(event: Event): Promise<void> {
    event.preventDefault();
    this.unchanged.set(false);
    this.failure.set(null);
    const form = event.target as HTMLElement;
    if (!this.check() || this.saving()) {
      whenDrawn(() => focusFirstError(form));
      return;
    }
    const connector = this.kindValue() === 'connector';
    const settings = connector ? this.settings() : {};
    if (settings === null) {
      whenDrawn(() => focusFirstError(form));
      return;
    }
    if (connector && this.code()) {
      // The schedule has its own field on the edit form: it wins over a `schedule` typed in the settings.
      delete settings['schedule'];
      if (this.schedule().trim()) settings['schedule'] = this.schedule().trim();
    }
    const priority = this.priority().trim() === '' ? null : Number(this.priority());
    const config = connector ? { settings, secret_name: this.secretName().trim() || null } : undefined;
    const fields = {
      label: this.label().trim(),
      organization_id: this.organization(),
      subject: this.subject().trim() || null,
      roles: ROLES.filter((r) => this.chosenRoles().has(r)),
      enabled: this.enabled(),
      on_missing: this.onMissing(),
      ...this.limits(),
    };
    const change = { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
    this.writer.remember(this.author());
    this.saving.set(true);
    try {
      const code = this.code();
      let saved: Source;
      if (code) {
        const patch = this.patch(fields, priority, config);
        if (patch === null) {
          this.unchanged.set(true);
          return;
        }
        saved = await this.recon.updateSource(code, patch, change);
      } else {
        const body: SourceIn = {
          ...fields,
          code: this.codeValue().trim(),
          kind: this.kindValue(),
          connector: connector ? (this.connector() as SourceIn['connector']) : null,
          priority,
          config: config ?? null,
        };
        saved = await this.recon.createSource(body, change);
        // "Add a source" goes on with its next step: the mapping (UX plan step U16).
        const next = stepLink(saved.code, 1);
        await this.router.navigate(next.path, { queryParams: next.query });
        return;
      }
      await this.router.navigate(['/sources', saved.code]);
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      this.failure.set(saveErrorText(status, e instanceof ApiError ? e.message : '', 'The source'));
    } finally {
      this.saving.set(false);
    }
  }

  /** Only what changed, with the version read; null when nothing changed. */
  private patch(
    fields: Pick<SourcePatch, 'label' | 'organization_id' | 'subject' | 'roles' | 'enabled' | 'on_missing' | 'missing_grace_runs' | Limit>,
    priority: number | null,
    config: SourcePatch['config'] | undefined,
  ): SourcePatch | null {
    const s = this.original();
    if (!s) {
      return null;
    }
    const patch: SourcePatch = {};
    if (fields.label !== s.label) patch.label = fields.label;
    if (fields.organization_id !== (s.organization?.id ?? '')) patch.organization_id = fields.organization_id;
    if (fields.subject !== s.subject) patch.subject = fields.subject;
    if ((fields.roles ?? []).join(',') !== [...s.roles].sort((a, b) => ROLES.indexOf(a as Role) - ROLES.indexOf(b as Role)).join(',')) {
      patch.roles = fields.roles;
    }
    if (fields.enabled !== s.enabled) patch.enabled = fields.enabled;
    if (fields.on_missing !== s.on_missing) patch.on_missing = fields.on_missing;
    if (fields.missing_grace_runs !== s.missing_grace_runs) patch.missing_grace_runs = fields.missing_grace_runs;
    for (const key of LIMITS) {
      if (fields[key] !== s[key]) patch[key] = fields[key];
    }
    if (priority !== null && priority !== s.priority) patch.priority = priority;
    if (s.kind === 'connector' && this.connector() !== s.connector) patch.connector = this.connector() as SourcePatch['connector'];
    if (config && sortedJson(config) !== sortedJson({ settings: s.config?.settings ?? {}, secret_name: s.config?.secret_name ?? null })) {
      patch.config = config;
    }
    if (Object.keys(patch).length === 0) {
      return null;
    }
    patch.row_version = s.row_version;
    return patch;
  }
}
