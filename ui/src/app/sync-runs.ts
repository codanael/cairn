import { DatePipe } from '@angular/common';
import { Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Title } from '@angular/platform-browser';
import { ActivatedRoute, ParamMap, Router, RouterLink } from '@angular/router';
import { Run, RunChangeSet, RunItem, Source } from './api';
import { ApiError } from './api.service';
import { Auth } from './auth';
import { Author } from './author';
import { errorText } from './format';
import { ReconApi, RunItemFilter } from './recon-api';
import { mayChangeSources } from './sources-access';
import { profilesOf } from './profile';
import { countsText, mayManageRuns, planText, runActionError, runStateText, runSummary } from './run-text';
import { NEEDS_ACTION } from './todo-rows';
import { DetailLayout } from './ui/detail-layout';
import { Facts } from './ui/facts';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Section } from './ui/section';
import { Pill } from './ui/status';
import { Table, TableScroll } from './ui/table';

// The Sync runs pages (roadmap 4.8): every run the user may read, and one run with its records and change sets.

const LIMIT = 50;
const ITEMS = 100;

/** The states a person filters by, in the order of a run. (`held` is not used: a run that waits is `planned`.) */
export const STATES: Run['state'][] = ['open', 'loaded', 'matching', 'planned', 'applying', 'done', 'failed', 'cancelled'];

const CANCELLABLE: Run['state'][] = ['open', 'loaded', 'matching', 'planned', 'applying', 'held'];

// What the apply step did, in the order people read it.
const RESULT_WORDS: [string, string][] = [
  ['created', 'created'],
  ['updated', 'updated'],
  ['failed', 'with an error'],
  ['retired', 'retired'],
  ['deleted', 'deleted'],
  ['party_created', 'people or teams created'],
  ['party_updated', 'people or teams updated'],
  ['party_deactivated', 'people or teams deactivated'],
  ['party_error', 'people or teams with an error'],
];

const BATCH_KINDS: Record<RunChangeSet['kind'], string> = {
  write: 'Items',
  claims: 'Source values',
  links: 'Relationships',
  missing: 'Missing records',
  seen: 'Last seen',
};

const ACTIONS: Record<NonNullable<RunItem['action']>, string> = {
  create: 'Create',
  update: 'Update',
  unchanged: 'Unchanged',
  link: 'Relationships',
  retire: 'Retire',
  delete: 'Delete',
  missing: 'Missing',
  review: 'To review',
  error: 'Error',
  skip: 'Skipped',
};

const RESULTS: Record<NonNullable<RunItem['result']>, string> = {
  created: 'Created',
  updated: 'Updated',
  unchanged: 'No change',
  gone: 'Claims removed',
  retired: 'Retired',
  deleted: 'Deleted',
  error: 'Error',
};

/** What a run wrote, in words: "2 created, 1 with an error". Empty before the apply step. */
export function resultText(counts: Record<string, number> | null | undefined): string {
  const c = counts ?? {};
  return RESULT_WORDS.filter(([key]) => (c[key] ?? 0) > 0)
    .map(([key, words]) => `${c[key]} ${words}`)
    .join(', ');
}

/** The choice of the filter State: one state, every run (`all`), or the runs that need a person (`needs_action`). */
export type RunStateFilter = Run['state'] | 'all' | typeof NEEDS_ACTION;

/** The filters of the list of runs, from the address. */
export interface RunFilters {
  source: string;
  state: RunStateFilter;
  offset: number;
}

/**
 * The filters of the address. Without `state`, the default of the person (`fallback`): "Needs action" for Data care
 * and an administrator (UX plan step U15), every run for the others. `?state=all` and `?state=needs_action` say it.
 */
export function runFiltersOf(params: ParamMap, fallback: 'all' | typeof NEEDS_ACTION = 'all'): RunFilters {
  const state = params.get('state') ?? '';
  const offset = Number(params.get('offset') ?? '0');
  const known = state === 'all' || state === NEEDS_ACTION || (STATES as string[]).includes(state);
  return {
    source: params.get('source') ?? '',
    state: known ? (state as RunStateFilter) : fallback,
    offset: Number.isInteger(offset) && offset > 0 ? offset : 0,
  };
}

/** The default of the filter State: the runs that need a person for Data care and an administrator. */
export function defaultRunState(profiles: readonly string[]): 'all' | typeof NEEDS_ACTION {
  return profiles.includes('data-care') || profiles.includes('administrator') ? NEEDS_ACTION : 'all';
}

/** The list of runs (`/sync-runs`): filters by source and state, and the sources with no recent successful run. */
@Component({
  selector: 'app-sync-runs',
  imports: [RouterLink, DatePipe, Loading, Message, PageHeader, Pill, Section, Table, TableScroll],
  host: { class: 'c-page--list' },
  styles: `
    .c-runs .filters { align-items: flex-end; margin: 0 0 var(--space-2); }
    .c-runs .filters .actions { margin: 0; }
    .c-runs__state { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-1) var(--space-2); }
    .c-runs__switch { margin: 0 0 var(--space-3); }
    @media print { .c-runs__switch { display: none; } }
    .c-runs__pages { display: flex; gap: var(--space-3); padding: var(--space-3) 0; }
    @media print { .c-runs__pages { display: none; } }
  `,
  template: `
    <header appPageHeader heading="Sync runs">
      <ng-container ngProjectAs="[pageMeta]">
        <span>Every run of the sources you may read, newest first, with what it received and what it wrote.</span>
      </ng-container>
    </header>

    @if (silent().length > 0) {
      <section appSection id="silent">
        <h2>Sources with no recent successful run</h2>
        <ul id="silent-sources">
          @for (s of silent(); track s.code) {
            <li>
              <a [routerLink]="['/sources', s.code]">{{ s.label }}</a>: no successful run since
              {{ s.silent_since | date: 'yyyy-MM-dd HH:mm' : 'UTC' }} UTC
            </li>
          }
        </ul>
      </section>
    }

    <section appSection id="all-runs" class="c-runs">
      <h2>Runs</h2>
      <form class="filters" aria-label="Filter the runs" (submit)="apply($event, src.value, st.value)">
        <label>
          Source
          <select #src name="source">
            <option value="" [selected]="!filters().source">All sources</option>
            @for (s of sources(); track s.code) {
              <option [value]="s.code" [selected]="s.code === filters().source">{{ s.label }}</option>
            }
          </select>
        </label>
        <label>
          State
          <select #st name="state">
            <option [value]="needsAction" [selected]="filters().state === needsAction">Needs action (waiting, held, failed)</option>
            <option value="all" [selected]="filters().state === 'all'">All states</option>
            @for (s of states; track s) {
              <option [value]="s" [selected]="s === filters().state">{{ state(s) }}</option>
            }
          </select>
        </label>
        <div class="actions"><button type="submit">Show</button></div>
      </form>
      @if (filters().state === needsAction) {
        <p class="c-runs__switch"><a routerLink="/sync-runs" [queryParams]="{ state: 'all', source: filters().source || null }" id="all-runs-link">Show all runs</a></p>
      } @else if (filters().state === 'all') {
        <p class="c-runs__switch"><a routerLink="/sync-runs" [queryParams]="{ state: needsAction, source: filters().source || null }" id="needs-action-link">Show only the runs that need action</a></p>
      }

      @if (failure(); as message) {
        <p appMessage kind="error" role="alert">{{ message }}</p>
      } @else if (runs(); as list) {
        @if (list.length === 0) {
          <p class="count">{{ filters().state === needsAction ? noneNeedsAction : 'No runs match.' }}</p>
        } @else {
          <div appTableScroll label="Runs, newest first" [top]="filters().offset">
            <table appTable id="sync-runs">
              <caption class="visually-hidden">
                Sync runs, newest first
              </caption>
              <thead>
                <tr>
                  <th scope="col" class="is-num">Run</th>
                  <th scope="col">Source</th>
                  <th scope="col">Started (UTC)</th>
                  <th scope="col">State</th>
                  <th scope="col">Records</th>
                  <th scope="col">Result</th>
                </tr>
              </thead>
              <tbody>
                @for (r of list; track r.id) {
                  <tr>
                    <th scope="row" class="is-num"><a [routerLink]="['/sync-runs', r.id]" [attr.aria-label]="'Run ' + r.id">{{ r.id }}</a></th>
                    <td>{{ r.source_label }}</td>
                    <td>{{ r.started_at | date: 'yyyy-MM-dd HH:mm' : 'UTC' }}</td>
                    <td class="is-wrap">
                      <span class="c-runs__state">
                        @if (r.state === 'failed') {
                          <span appPill class="field-error">{{ state(r.state) }}</span>
                        } @else {
                          <span>{{ state(r.state) }}</span>
                        }
                        @if (r.stop_reason && (r.state === 'planned' || r.state === 'held')) {
                          <span appPill kind="warning">Safety stop</span>
                        }
                      </span>
                      @if (r.stop_reason) {
                        <div class="muted">{{ r.stop_reason }}</div>
                      }
                      @if (r.message) {
                        <div class="error-text">{{ r.message }}</div>
                      }
                    </td>
                    <td class="is-wrap">{{ counts(r.received) }}</td>
                    <td class="is-wrap">{{ outcome(r) }}</td>
                  </tr>
                }
              </tbody>
            </table>
          </div>
        }
        @if (filters().offset > 0 || more()) {
          <nav class="c-runs__pages" aria-label="Pages">
            <button type="button" [disabled]="filters().offset === 0" (click)="page(-1)">Newer</button>
            <button type="button" [disabled]="!more()" (click)="page(1)">Older</button>
          </nav>
        }
      } @else {
        <p appLoading>Loading…</p>
      }
    </section>
  `,
})
export class SyncRuns {
  private readonly recon = inject(ReconApi);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);
  private readonly auth = inject(Auth);

  protected readonly states = STATES;
  protected readonly needsAction = NEEDS_ACTION;
  protected readonly noneNeedsAction = "No run needs action: none waits for approval, and no source's last run failed.";
  /** The default of the filter State for this person. */
  private readonly fallback = defaultRunState(profilesOf(this.auth.mode(), this.auth.user()?.roles));
  protected readonly filters = signal<RunFilters>({ source: '', state: this.fallback, offset: 0 });
  protected readonly sources = signal<Source[]>([]);
  protected readonly silent = computed(() => this.sources().filter((s) => s.silent_since));
  protected readonly runs = signal<Run[] | null>(null);
  protected readonly more = signal(false);
  protected readonly failure = signal<string | null>(null);
  protected readonly state = runStateText;
  protected readonly counts = countsText;
  private latest = 0;

  constructor() {
    void this.recon.sources().then(
      (list) => this.sources.set(list.filter((s) => s.kind !== 'manual')),
      () => this.sources.set([]),
    );
    this.route.queryParamMap.pipe(takeUntilDestroyed()).subscribe((params) => {
      this.filters.set(runFiltersOf(params, this.fallback));
      void this.load();
    });
  }

  protected outcome(r: Run): string {
    return resultText(r.counts) || (r.state === 'planned' ? planText(r.counts) : '') || '—';
  }

  protected apply(event: Event, source: string, state: string): void {
    event.preventDefault();
    const queryParams = { source: source || null, state: state || null, offset: null };
    void this.router.navigate([], { relativeTo: this.route, queryParams, queryParamsHandling: 'merge' });
  }

  protected page(step: number): void {
    const offset = Math.max(0, this.filters().offset + step * LIMIT);
    void this.router.navigate([], { relativeTo: this.route, queryParams: { offset: offset || null }, queryParamsHandling: 'merge' });
  }

  private async load(): Promise<void> {
    const ticket = ++this.latest;
    const f = this.filters();
    try {
      const found = await this.recon.runs({
        ...(f.source ? { source: f.source } : {}),
        ...(f.state === NEEDS_ACTION ? { needs_action: true } : f.state !== 'all' ? { state: f.state } : {}),
        limit: LIMIT,
        offset: f.offset,
      });
      if (ticket === this.latest) {
        this.runs.set(found.items);
        this.more.set(found.more);
        this.failure.set(null);
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.runs.set(null);
        this.failure.set(errorText(e instanceof ApiError ? e.status : null, 'The runs'));
      }
    }
  }
}

/** One run (`/sync-runs/:id`): its facts, approve or cancel, its records with their action and messages, and the
 * change sets it wrote. */
@Component({
  selector: 'app-sync-run',
  imports: [RouterLink, DatePipe, DetailLayout, Facts, Loading, Message, PageHeader, Pill, Section, Table, TableScroll],
  host: { class: 'c-page--detail' },
  styles: `
    .c-run .filters { margin: 0 0 var(--space-2); }
    .c-run__more { margin: var(--space-2) 0; }
    .c-run__summary { margin: 0 0 var(--space-4); max-width: 80ch; font-size: 15px; color: var(--text-strong); }
    @media print { .c-run__more { display: none; } }
  `,
  template: `
    <p class="c-back"><a routerLink="/sync-runs" [queryParams]="{ state: 'all' }">← All sync runs</a></p>
    @if (error(); as message) {
      <header appPageHeader heading="Sync run"></header>
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (run(); as r) {
      <header appPageHeader [heading]="'Run ' + r.id + ' of ' + r.source_label">
        <ng-container ngProjectAs="[pageMeta]">
          @if (r.state === 'failed') {
            <span appPill>Failed</span>
          }
          @if (r.stop_reason && (r.state === 'planned' || r.state === 'held')) {
            <span appPill kind="warning">Safety stop</span>
          }
          <span>{{ r.started_at | date: 'yyyy-MM-dd HH:mm' : 'UTC' }} UTC</span>
        </ng-container>
        <ng-container ngProjectAs="[pageActions]">
          @if (manager()) {
            @if (r.state === 'planned') {
              @if (r.file) {
                <a routerLink="/import/file" [queryParams]="{ run: r.id }">Open the import of this file</a>
              } @else if (mayApprove()) {
                <button type="button" [disabled]="busy()" [attr.aria-label]="'Approve run ' + r.id" (click)="approve(r)">Approve</button>
              }
            }
            @if (cancellable(r)) {
              @if (confirming()) {
                <span>Nothing more of run {{ r.id }} is applied.</span>
                <button type="button" [disabled]="busy()" (click)="cancel(r)">Cancel the run</button>
                <button type="button" [disabled]="busy()" (click)="confirming.set(false)">Keep it</button>
              } @else {
                <button type="button" [disabled]="busy()" [attr.aria-label]="'Cancel run ' + r.id" (click)="confirming.set(true)">Cancel</button>
              }
            }
          }
        </ng-container>
      </header>
      <p class="c-run__summary" id="run-summary">{{ summary(r) }}</p>
      @if (notice(); as text) {
        <p appMessage kind="success" role="status">{{ text }}</p>
      }
      @if (actionError(); as text) {
        <p appMessage kind="error" role="alert">{{ text }}</p>
      }

      <div appDetailLayout class="c-run">
        <aside class="c-detail__side" aria-label="Key facts">
          <dl appFacts [stack]="true">
            <dt>Source</dt>
            <dd><a [routerLink]="['/sources', r.source]">{{ r.source_label }}</a></dd>
            <dt>State</dt>
            <dd>
              <span [class.field-error]="r.state === 'failed'">{{ state(r.state) }}</span>
              @if (r.state === 'applying' && r.progress; as p) {
                (batch {{ p.done }} of {{ p.total }})
              }
            </dd>
            @if (r.stop_reason) {
              <dt>Why it waits</dt>
              <dd>{{ r.stop_reason }}</dd>
            }
            @if (r.message) {
              <dt>Message</dt>
              <dd class="error-text">{{ r.message }}</dd>
            }
            <dt>Started (UTC)</dt>
            <dd>{{ r.started_at | date: 'yyyy-MM-dd HH:mm:ss' : 'UTC' }} by {{ r.started_by }}</dd>
            <dt>Ended (UTC)</dt>
            <dd>{{ r.ended_at ? (r.ended_at | date: 'yyyy-MM-dd HH:mm:ss' : 'UTC') : '—' }}</dd>
            @if (r.approved_by) {
              <dt>Approved by</dt>
              <dd>{{ r.approved_by }}</dd>
            }
            <dt>List</dt>
            <dd>{{ r.full ? 'Full list' + (r.record_types.length ? ' of ' + r.record_types.join(', ') : '') : 'Part of the list' }}</dd>
            <dt>Records</dt>
            <dd>{{ counts(r.received) }}</dd>
            @if (plan(r.counts); as text) {
              <dt>Plan</dt>
              <dd>{{ text }}</dd>
            }
            @if (result(r.counts); as text) {
              <dt>Result</dt>
              <dd>{{ text }}</dd>
            }
          </dl>
        </aside>
        <div class="c-detail__main">
          <section appSection id="records">
            <h2>Records</h2>
            <form class="filters" aria-label="Filter the records" (submit)="$event.preventDefault()">
              <label>
                Show
                <select #show name="show" (change)="choose(show.value)">
                  <option value="" [selected]="filter() === ''">All records</option>
                  <option value="errors" [selected]="filter() === 'errors'">Records with an error</option>
                  @for (a of actions; track a[0]) {
                    <option [value]="a[0]" [selected]="filter() === a[0]">Action: {{ a[1] }}</option>
                  }
                </select>
              </label>
            </form>
            @if (itemError(); as message) {
              <p appMessage kind="error" role="alert">{{ message }}</p>
            } @else if (items(); as list) {
              @if (list.length === 0) {
                <p class="count">No records.</p>
              } @else {
                <div appTableScroll [label]="'Records of run ' + r.id">
                  <table appTable id="run-items">
                    <caption class="visually-hidden">
                      Records of run {{ r.id }}
                    </caption>
                    <thead>
                      <tr>
                        <th scope="col">Record</th>
                        <th scope="col">Action</th>
                        <th scope="col">Item</th>
                        <th scope="col">Result</th>
                        <th scope="col">Messages</th>
                      </tr>
                    </thead>
                    <tbody>
                      @for (i of list; track i.record_id) {
                        <tr>
                          <th scope="row">
                            {{ i.key }}
                            <div class="muted">{{ i.record_type }}</div>
                          </th>
                          <td [class.field-error]="i.action === 'error'">{{ action(i) }}</td>
                          <td>
                            @if (i.item; as item) {
                              <a [routerLink]="['/cis', item.id]" [queryParams]="{ tab: 'sources' }">{{ item.name }}</a>
                            } @else {
                              {{ i.name ?? '—' }}
                            }
                            @if (i.class_code) {
                              <div class="muted">{{ i.class_code }}</div>
                            }
                          </td>
                          <td [class.field-error]="i.result === 'error'">{{ outcome(i) }}</td>
                          <td class="is-wrap">
                            @for (m of i.messages; track $index) {
                              <div class="error-text">{{ m }}</div>
                            }
                            @if (i.note) {
                              <div class="muted">{{ i.note }}</div>
                            }
                          </td>
                        </tr>
                      }
                    </tbody>
                  </table>
                </div>
                @if (moreItems()) {
                  <p class="c-run__more"><button type="button" [disabled]="loadingItems()" (click)="moreRecords()">More records</button></p>
                }
              }
            } @else {
              <p appLoading>Loading…</p>
            }
          </section>

          <section appSection id="change-sets">
            <h2>Change sets</h2>
            @if (changeError(); as message) {
              <p appMessage kind="error" role="alert">{{ message }}</p>
            } @else if (changeSets(); as sets) {
              @if (sets.length === 0) {
                <p class="count">The run wrote nothing yet.</p>
              } @else {
                <div appTableScroll [label]="'Change sets of run ' + r.id">
                  <table appTable id="run-change-sets">
                    <caption class="visually-hidden">
                      Change sets of run {{ r.id }}, oldest first
                    </caption>
                    <thead>
                      <tr>
                        <th scope="col" class="is-num">Change set</th>
                        <th scope="col">What</th>
                        <th scope="col">When (UTC)</th>
                        <th scope="col">By</th>
                        <th scope="col">Items changed</th>
                      </tr>
                    </thead>
                    <tbody>
                      @for (c of sets; track c.id) {
                        <tr>
                          <th scope="row" class="is-num">{{ c.id }}</th>
                          <td>{{ kind(c) }}</td>
                          <td>{{ c.at | date: 'yyyy-MM-dd HH:mm:ss' : 'UTC' }}</td>
                          <td>{{ c.actor }}</td>
                          <td class="is-wrap">
                            @for (item of c.first_items; track item.id) {
                              <a [routerLink]="['/cis', item.id]" [queryParams]="{ tab: 'sources' }">{{ item.name }}</a>{{ $last ? '' : ', ' }}
                            }
                            @if (c.items > c.first_items.length) {
                              <span class="muted"> and {{ c.items - c.first_items.length }} more</span>
                            }
                            @if (c.items === 0) {
                              —
                            }
                          </td>
                        </tr>
                      }
                    </tbody>
                  </table>
                </div>
                <p class="muted">The page of each item shows its history.</p>
              }
            } @else {
              <p appLoading>Loading…</p>
            }
          </section>
        </div>
      </div>
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class SyncRun {
  /** The `:id` of the route. */
  readonly id = input.required<string>();
  private readonly recon = inject(ReconApi);
  private readonly auth = inject(Auth);
  private readonly writer = inject(Author);
  private readonly title = inject(Title);

  protected readonly run = signal<Run | null>(null);
  protected readonly source = signal<Source | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly items = signal<RunItem[] | null>(null);
  protected readonly moreItems = signal(false);
  protected readonly loadingItems = signal(false);
  protected readonly itemError = signal<string | null>(null);
  protected readonly filter = signal('');
  protected readonly changeSets = signal<RunChangeSet[] | null>(null);
  protected readonly changeError = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly confirming = signal(false);
  protected readonly notice = signal<string | null>(null);
  protected readonly actionError = signal<string | null>(null);
  /** An administrator or an importer (or everyone with sign-in off) approves and cancels runs; the API checks it. */
  protected readonly manager = computed(() => mayManageRuns(this.auth));
  /** Only an administrator approves the first run of a source. */
  protected readonly mayApprove = computed(() => !!this.source()?.first_run_approved || mayChangeSources(this.auth));
  protected readonly actions = Object.entries(ACTIONS);
  protected readonly state = runStateText;
  protected readonly counts = countsText;
  protected readonly plan = planText;
  protected readonly result = resultText;
  /** The run in one sentence (UX plan section 5.6). */
  protected readonly summary = runSummary;
  /** The current reading of the page: a newer one (another run) wins. */
  private latest = 0;

  constructor() {
    effect(() => {
      const id = Number(this.id());
      untracked(() => void this.load(id));
    });
  }

  protected action(i: RunItem): string {
    return i.action ? ACTIONS[i.action] : '—';
  }

  protected outcome(i: RunItem): string {
    return i.result ? RESULTS[i.result] : '—';
  }

  protected kind(c: RunChangeSet): string {
    return BATCH_KINDS[c.kind] ?? c.kind;
  }

  protected cancellable(r: Run): boolean {
    return CANCELLABLE.includes(r.state);
  }

  protected choose(value: string): void {
    this.filter.set(value);
    const r = this.run();
    if (r) {
      void this.loadItems(r.id, 0);
    }
  }

  protected moreRecords(): void {
    const r = this.run();
    if (r) {
      void this.loadItems(r.id, this.items()?.length ?? 0);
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
    this.notice.set(null);
    this.actionError.set(null);
    try {
      this.notice.set(await change());
    } catch (e) {
      this.actionError.set(runActionError(r.id, e instanceof ApiError ? e.status : null, e instanceof ApiError ? e.message : ''));
    } finally {
      this.busy.set(false);
      this.confirming.set(false);
    }
    try {
      const fresh = await this.recon.run(r.id);
      if (fresh) {
        this.run.set(fresh);
      }
    } catch {
      // The notice or the error above says what happened; the facts stay as they were.
    }
  }

  private filterQuery(): RunItemFilter {
    const f = this.filter();
    if (f === 'errors') {
      return { errors: true };
    }
    return f ? { action: f as RunItemFilter['action'] } : {};
  }

  private async loadItems(runId: number, offset: number): Promise<void> {
    const ticket = this.latest;
    const filter = this.filter();
    this.loadingItems.set(true);
    try {
      const page = await this.recon.runItems(runId, ITEMS, offset, this.filterQuery());
      if (ticket === this.latest && filter === this.filter()) {
        this.items.set(offset === 0 ? page.items : [...(this.items() ?? []), ...page.items]);
        this.moreItems.set(page.more);
        this.itemError.set(null);
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.itemError.set(errorText(e instanceof ApiError ? e.status : null, 'The records of this run'));
      }
    } finally {
      this.loadingItems.set(false);
    }
  }

  private async load(id: number): Promise<void> {
    const ticket = ++this.latest;
    this.run.set(null);
    this.error.set(null);
    this.items.set(null);
    this.itemError.set(null);
    this.changeSets.set(null);
    this.changeError.set(null);
    this.source.set(null);
    this.notice.set(null);
    this.actionError.set(null);
    this.confirming.set(false);
    let r: Run | null;
    try {
      r = Number.isInteger(id) && id > 0 ? await this.recon.run(id) : null;
    } catch (e) {
      if (ticket === this.latest) {
        this.error.set(errorText(e instanceof ApiError ? e.status : null, 'This run'));
      }
      return;
    }
    if (ticket !== this.latest) {
      return;
    }
    if (!r) {
      this.error.set('This run was not found, or you may not read it.');
      return;
    }
    this.run.set(r);
    this.title.setTitle(`Run ${r.id} · Sync runs · Cairn`);
    void this.recon.source(r.source).then(
      (s) => ticket === this.latest && this.source.set(s),
      () => undefined,
    );
    void this.loadItems(r.id, 0);
    try {
      const sets = await this.recon.runChangeSets(r.id);
      if (ticket === this.latest) {
        this.changeSets.set(sets.change_sets);
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.changeError.set(errorText(e instanceof ApiError ? e.status : null, 'The change sets of this run'));
      }
    }
  }
}
