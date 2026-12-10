import { DatePipe } from '@angular/common';
import { Component, computed, effect, inject, input, output, signal, untracked } from '@angular/core';
import { Title } from '@angular/platform-browser';
import { Router, RouterLink } from '@angular/router';
import { Run, Source, SourceChange, SourceIn, SourcePatch } from './api';
import { ApiError, ApiService } from './api.service';
import { Auth } from './auth';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { saveErrorText } from './edit';
import { errorText } from './format';
import { organizationOptions } from './party';
import { ReconApi } from './recon-api';
import { mayChangeSources } from './sources-access';

// The guard and the check live in a small file, for the routes (see app.routes.ts); kept here for older imports.
export { mayChangeSources, sourceAdmins } from './sources-access';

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
const RUN_STATES: Record<Run['state'], string> = {
  open: 'Receiving records',
  loaded: 'Received',
  matching: 'Matching',
  planned: 'Waiting for approval',
  applying: 'Applying',
  done: 'Done',
  held: 'Waiting for approval',
  failed: 'Failed',
  cancelled: 'Cancelled',
};
// Never `admin`: a run writes as a normal client (the database refuses it too).
const ROLES = ['importer', 'product-owner', 'risk-manager', 'rssi', 'it-manager'] as const;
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

const CANCELLABLE: Run['state'][] = ['open', 'loaded', 'matching', 'planned', 'applying', 'held'];

// What the plan of a run would do, in the order people read it.
const PLAN_WORDS: [string, string][] = [
  ['create', 'to create'],
  ['update', 'to update'],
  ['unchanged', 'unchanged'],
  ['review', 'to review'],
  ['error', 'with an error'],
  ['skip', 'skipped'],
  ['missing', 'missing'],
  ['retire', 'to retire'],
  ['delete', 'to delete'],
];

/** The plan of a run in words: "10 records: 2 to create, 7 unchanged, 1 missing, 1 to retire". Empty without counts. */
export function planText(counts: Record<string, number> | null | undefined): string {
  const c = counts ?? {};
  const parts = PLAN_WORDS.filter(([key]) => (c[key] ?? 0) > 0).map(([key, words]) => `${c[key]} ${words}`);
  if (c['records'] === undefined && parts.length === 0) {
    return '';
  }
  const records = c['records'] ?? 0;
  return `${records} ${records === 1 ? 'record' : 'records'}${parts.length ? ': ' + parts.join(', ') : ''}`;
}

/** A whole number typed in a form, or null when empty; NaN when it is not a whole number from min to max. */
export function wholeNumber(text: string, min: number, max: number): number | null {
  const value = text.trim();
  if (value === '') {
    return null;
  }
  const n = Number(value);
  return Number.isInteger(n) && n >= min && n <= max ? n : NaN;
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

/** True for an administrator or an importer, or for everyone with sign-in off: they approve and cancel runs. */
export function mayManageRuns(auth: Pick<Auth, 'mode' | 'user'>): boolean {
  const roles = auth.user()?.roles ?? [];
  return auth.mode() === 'open' || roles.includes('admin') || roles.includes('importer');
}

/** Why approving or cancelling a run failed, in plain words. */
export function runActionError(id: number, status: number | null, message: string): string {
  if (status === null) {
    return `Run ${id} could not be changed: the server cannot be reached.`;
  }
  if (status === 403) {
    return `You may not change run ${id}${message ? `: ${message}.` : '.'}`;
  }
  if (status === 404) {
    return `Run ${id} no longer exists, or you may not read it.`;
  }
  if (status === 422 && message) {
    return `Run ${id} could not be changed: ${message}.`;
  }
  return `Run ${id} could not be changed: the server answered with an error (${status}).`;
}

export function runStateText(state: Run['state']): string {
  return RUN_STATES[state] ?? state;
}

/** The records of a run, by type: "vm 120, host 8". */
export function countsText(counts: Record<string, number> | null | undefined): string {
  const entries = Object.entries(counts ?? {}).sort(([a], [b]) => a.localeCompare(b));
  return entries.length === 0 ? '—' : entries.map(([type, n]) => `${type} ${n}`).join(', ');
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
  template: `
    @if (run(); as r) {
      <div class="held-run">
        <p>Run {{ r.id }}: {{ plan(r.counts) || 'no plan yet' }}</p>
        @if (r.stop_reason) {
          <p class="muted">Why it waits: {{ r.stop_reason }}</p>
        }
        @if (manager()) {
          <p class="actions">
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
      <p class="message error" role="alert">{{ text }}</p>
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
  imports: [RouterLink, DatePipe, HeldRun],
  template: `
    <h1>Sources</h1>
    @if (admin()) {
      <p class="actions"><a routerLink="/sources/new">Add a source</a></p>
    }
    <p class="see-also">
      See also: <a routerLink="/sync-runs">Sync runs</a> · <a routerLink="/identification-rules">Identification rules</a> ·
      <a routerLink="/sync-review">Records to review</a> ·
      <a routerLink="/recon-rules">Which source wins</a>
    </p>
    @if (error(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (sources(); as list) {
      <table>
        <caption class="visually-hidden">
          Sources, by code
        </caption>
        <thead>
          <tr>
            <th scope="col">Source</th>
            <th scope="col">Kind</th>
            <th scope="col">Owner organization</th>
            <th scope="col">On</th>
            <th scope="col">Last run (UTC)</th>
          </tr>
        </thead>
        <tbody>
          @for (s of list; track s.code) {
            <tr>
              <th scope="row">
                <a [routerLink]="['/sources', s.code]">{{ s.label }}</a>
                <div class="muted">{{ s.code }}</div>
              </th>
              <td>{{ kind(s) }}</td>
              <td>{{ s.organization?.name ?? '—' }}</td>
              <td>{{ s.enabled ? 'On' : 'Off' }}</td>
              <td>
                @if (s.last_run; as r) {
                  <span [class.field-error]="r.state === 'failed'">{{ state(r.state) }}</span>
                  <div class="muted">{{ r.started_at | date: 'yyyy-MM-dd HH:mm' : 'UTC' }}</div>
                  @if (r.state === 'planned') {
                    <app-held-run [source]="s.code" [label]="s.label" [mayApprove]="s.first_run_approved || admin()" (changed)="changed($event)" />
                  }
                } @else {
                  —
                }
                @if (s.silent_since) {
                  <div class="muted">No successful run since {{ s.silent_since | date: 'yyyy-MM-dd HH:mm' : 'UTC' }}</div>
                }
              </td>
            </tr>
          }
        </tbody>
      </table>
    } @else {
      <p class="message" role="status">Loading…</p>
    }
    @if (notice(); as text) {
      <p class="message" role="status">{{ text }}</p>
    }
  `,
})
export class Sources {
  private readonly recon = inject(ReconApi);
  private readonly auth = inject(Auth);
  protected readonly admin = computed(() => mayChangeSources(this.auth));
  protected readonly sources = signal<Source[] | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly notice = signal<string | null>(null);
  protected readonly kind = kindText;
  protected readonly state = runStateText;

  constructor() {
    void this.load();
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
}

/** One source: its settings, its latest runs and, for administrators, its history. */
@Component({
  selector: 'app-source-detail',
  imports: [RouterLink, DatePipe],
  template: `
    <p><a routerLink="/sources">← All sources</a></p>
    @if (error(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (source(); as s) {
      <h1>{{ s.label }}</h1>
      @if (admin() && s.kind !== 'manual') {
        <p class="actions"><a [routerLink]="['/sources', s.code, 'edit']">Edit</a></p>
      }
      @if (s.kind !== 'manual') {
        <p class="see-also"><a [routerLink]="['/sources', s.code, 'mapping']">Mapping and owner rules</a></p>
      }
      <dl class="facts">
        <dt>Code</dt>
        <dd>{{ s.code }}</dd>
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
            <pre>{{ settings(c.settings) }}</pre>
          </dd>
        }
      </dl>

      @if (s.kind !== 'manual') {
        <h2>Runs</h2>
        <p class="see-also"><a routerLink="/sync-runs" [queryParams]="{ source: s.code }">All runs of this source, with their records</a></p>
        @if (runError(); as message) {
          <p class="message error" role="alert">{{ message }}</p>
        } @else if (runs(); as list) {
          @if (list.length === 0) {
            <p class="muted">No runs.</p>
          } @else {
            <table id="runs">
              <caption class="visually-hidden">
                Runs of {{ s.label }}, newest first
              </caption>
              <thead>
                <tr>
                  <th scope="col">Run</th>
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
                    <th scope="row">{{ r.id }}</th>
                    <td>
                      <span [class.field-error]="r.state === 'failed'">{{ state(r.state) }}</span>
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
                    <td>{{ counts(r.received) }}</td>
                    <td>{{ r.started_by }}</td>
                    @if (manager()) {
                      <td class="actions">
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
                      </td>
                    }
                  </tr>
                }
              </tbody>
            </table>
          }
          @if (notice(); as text) {
            <p class="message" role="status">{{ text }}</p>
          }
          @if (actionError(); as text) {
            <p class="message error" role="alert">{{ text }}</p>
          }
        } @else {
          <p class="message" role="status">Loading…</p>
        }
      }

      @if (admin()) {
        <h2>History</h2>
        @if (history(); as list) {
          @if (list.length === 0) {
            <p class="muted">No changes.</p>
          } @else {
            <table id="source-history">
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
                    <td>{{ change(h) }}</td>
                    <td>{{ h.change_set?.reason ?? '' }}</td>
                  </tr>
                }
              </tbody>
            </table>
          }
        }
      }
    } @else {
      <p class="message" role="status">Loading…</p>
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

  private async load(code: string): Promise<void> {
    try {
      const s = await this.recon.source(code);
      this.source.set(s);
      this.title.setTitle(`${s.label} · Sources · Cairn`);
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
  imports: [RouterLink, ChangeFields],
  template: `
    @if (code(); as c) {
      <p><a [routerLink]="['/sources', c]">← Back to the source</a></p>
      <h1>Edit {{ original()?.label ?? 'source' }}</h1>
    } @else {
      <p><a routerLink="/sources">← All sources</a></p>
      <h1>New source</h1>
    }
    @if (loadError(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (ready()) {
      <form class="edit" (submit)="save($event)" novalidate aria-label="Source">
        @if (failure(); as message) {
          <p class="message error" role="alert">{{ message }}</p>
        }
        @if (!code()) {
          <div class="field">
            <label for="s-code">Code</label>
            <input
              id="s-code"
              #cd
              aria-required="true"
              [value]="codeValue()"
              (input)="codeValue.set(cd.value)"
              [attr.aria-invalid]="!!codeError()"
              [attr.aria-describedby]="codeError() ? 'e-s-code' : 'h-s-code'"
            />
            <p class="muted" id="h-s-code">Lower case letters, digits, - and _. It never changes.</p>
            @if (codeError(); as e) {
              <p class="field-error" id="e-s-code">{{ e }}</p>
            }
          </div>
          <div class="field">
            <label for="s-kind">Kind</label>
            <select id="s-kind" #kd (change)="kindValue.set(asKind(kd.value))">
              @for (k of kinds; track k.value) {
                <option [value]="k.value" [selected]="k.value === kindValue()">{{ k.label }}</option>
              }
            </select>
          </div>
        }
        <div class="field">
          <label for="s-label">Name</label>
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
            <p class="field-error" id="e-s-label">{{ e }}</p>
          }
        </div>
        @if (kindValue() === 'connector') {
          <div class="field">
            <label for="s-connector">Connector</label>
            <select id="s-connector" #cn (change)="connector.set(cn.value)">
              @for (k of connectors; track k.value) {
                <option [value]="k.value" [selected]="k.value === connector()">{{ k.label }}</option>
              }
            </select>
          </div>
        }
        <div class="field">
          <label for="s-org">Owner organization</label>
          <select id="s-org" #og aria-required="true" (change)="organization.set(og.value)" [attr.aria-describedby]="orgError() ? 'e-s-org' : null">
            <option value="" [selected]="!organization()">Choose an organization</option>
            @for (o of organizations(); track o.id) {
              <option [value]="o.id" [selected]="o.id === organization()">{{ o.label }}</option>
            }
          </select>
          @if (orgError(); as e) {
            <p class="field-error" id="e-s-org">{{ e }}</p>
          }
        </div>
        <div class="field">
          <label for="s-subject">Client subject <span class="muted">(optional)</span></label>
          <input id="s-subject" #sj [value]="subject()" (input)="subject.set(sj.value)" aria-describedby="h-s-subject" />
          <p class="muted" id="h-s-subject">The sign-in subject of the client that sends the records of this source.</p>
        </div>
        <fieldset>
          <legend>Roles of its runs</legend>
          @for (r of roles; track r) {
            <label class="check">
              <input type="checkbox" [checked]="chosenRoles().has(r)" (change)="toggleRole(r)" />
              {{ r }}
            </label>
          }
        </fieldset>
        <div class="field">
          <label class="check">
            <input type="checkbox" id="s-enabled" [checked]="enabled()" (change)="enabled.set(!enabled())" />
            On
          </label>
        </div>
        <div class="field">
          <label for="s-priority">Priority <span class="muted">(optional, lower wins)</span></label>
          <input id="s-priority" #pr type="number" min="0" max="1000" [value]="priority()" (input)="priority.set(pr.value)" />
        </div>
        <fieldset>
          <legend>Records that are missing</legend>
          <div class="field">
            <label for="s-missing">When a record is missing</label>
            <select id="s-missing" #ms (change)="onMissing.set(asMissing(ms.value))" aria-describedby="h-s-missing">
              @for (o of missingChoices; track o.value) {
                <option [value]="o.value" [selected]="o.value === onMissing()">{{ o.label }}</option>
              }
            </select>
            <p class="muted" id="h-s-missing">For items this source made that no other source sees. Other items only lose the values of this source.</p>
          </div>
          <div class="field">
            <label for="s-grace">Full runs without the record before it counts <span class="muted">(1 to 100)</span></label>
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
              <p class="field-error" id="e-s-grace">{{ e }}</p>
            }
          </div>
          <div class="field">
            <label for="s-stale">Hours not seen before it counts <span class="muted">(optional, for a source that never sends its whole list)</span></label>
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
              <p class="field-error" id="e-s-stale">{{ e }}</p>
            }
          </div>
        </fieldset>
        <fieldset>
          <legend>Safety stop</legend>
          <p class="muted">A run that goes over a limit waits for approval. Leave a limit empty to turn it off. The first run always waits.</p>
          <div class="field">
            <label for="s-stop-missing">Missing records above (%) <span class="muted">(optional)</span></label>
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
              <p class="field-error" id="e-s-stop-missing">{{ e }}</p>
            }
          </div>
          <div class="field">
            <label for="s-stop-create">Items to create above (%) <span class="muted">(optional)</span></label>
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
              <p class="field-error" id="e-s-stop-create">{{ e }}</p>
            }
          </div>
          <div class="field">
            <label for="s-stop-update">Items to update above (%) <span class="muted">(optional)</span></label>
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
              <p class="field-error" id="e-s-stop-update">{{ e }}</p>
            }
          </div>
          <div class="field">
            <label for="s-stop-min">Full run below the records of the last one (%) <span class="muted">(optional)</span></label>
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
              <p class="field-error" id="e-s-stop-min">{{ e }}</p>
            }
          </div>
        </fieldset>
        @if (kindValue() === 'connector') {
          <div class="field">
            <label for="s-secret">Secret name <span class="muted">(optional)</span></label>
            <input id="s-secret" #sc [value]="secretName()" (input)="secretName.set(sc.value)" />
          </div>
          <div class="field">
            <label for="s-settings">Settings <span class="muted">(JSON, no password)</span></label>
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
              <p class="field-error" id="e-s-settings">{{ e }}</p>
            }
          </div>
        }
        <h2>About this change</h2>
        <app-change-fields prefix="s" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
        <div class="actions">
          <button type="submit" class="primary" [disabled]="saving()">{{ code() ? 'Save' : 'Add the source' }}</button>
          @if (code(); as c) {
            <a [routerLink]="['/sources', c]">Cancel</a>
          } @else {
            <a routerLink="/sources">Cancel</a>
          }
        </div>
        @if (unchanged()) {
          <p class="message" role="status">There are no changes to save.</p>
        }
      </form>
    } @else {
      <p class="message" role="status">Loading…</p>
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
        this.settingsText.set(JSON.stringify(s.config?.settings ?? {}, null, 2));
      }
      this.ready.set(true);
    } catch (e) {
      this.loadError.set(errorText(e instanceof ApiError ? e.status : null, code ? 'This source' : 'The form'));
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
    if (!this.check() || this.saving()) {
      return;
    }
    const connector = this.kindValue() === 'connector';
    const settings = connector ? this.settings() : {};
    if (settings === null) {
      return;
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
    if (config && JSON.stringify(config) !== JSON.stringify({ settings: s.config?.settings ?? {}, secret_name: s.config?.secret_name ?? null })) {
      patch.config = config;
    }
    if (Object.keys(patch).length === 0) {
      return null;
    }
    patch.row_version = s.row_version;
    return patch;
  }
}
