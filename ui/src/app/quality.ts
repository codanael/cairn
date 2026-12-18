import { DatePipe } from '@angular/common';
import { Component, computed, effect, inject, signal, untracked } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { Condition, QualityDay, QualityFindingPage, QualityRule, QualityRuleList, QualitySummary, SearchQuery } from './api';
import { ApiError, ApiService } from './api.service';
import { Author } from './author';
import { FilterData } from './filter-data';
import { errorText, words } from './format';
import { OrgScope, scopedFilterChoices } from './org-scope';
import { OrganizationChoice, organizationChoices } from './party';
import { QualityApi, QualityExportOptions } from './quality-api';
import { SPARK_HEIGHT, SPARK_WIDTH, countText, countsSentence, percentText, problemText, severityText, sparkPath, trendText } from './quality-rule';
import { Rights } from './rights';
import { saveFile } from './search-api';
import { conditionWords, fromQuery, sentence } from './search-query';
import { Facts } from './ui/facts';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Pagination } from './ui/pagination';
import { Section } from './ui/section';
import { Table, TableScroll } from './ui/table';
import { TableToolbar } from './ui/table-toolbar';

// The data quality pages (roadmap 6.4, design section 3.3, ADR 0058): the summary of every rule, and the page of one
// rule with its error list. Every count and every list holds only the items the user may read. The editor of a rule
// is in `quality-editor.ts`, a download of its own: only administrators need it.

const PAGE_SIZE = 50;
const MAX_OFFSET = 100_000;
const TREND_DAYS = 30;

/** The organization of the address (`?organization=`), or null for every organization the user reads. */
function organizationOf(value: string | null): string | null {
  return value && /^[0-9a-f-]{36}$/i.test(value) ? value : null;
}

/** A plain message for a failed call: the words of the server for a refused value, else the usual text. */
function refusal(e: unknown, what: string): string {
  if (e instanceof ApiError && (e.status === 409 || e.status === 422 || e.status === 503) && e.message) {
    return `${e.message.charAt(0).toUpperCase()}${e.message.slice(1)}.`;
  }
  if (e instanceof ApiError && e.status === 403) {
    return 'Only an administrator may do this.';
  }
  return errorText(e instanceof ApiError ? e.status : null, what);
}

interface CategoryRows {
  category: string;
  rules: QualityRule[];
}

/** The page "Data quality": every rule by category, with its counts, a trend of 30 days, and the counts per organization. */
@Component({
  selector: 'app-data-quality',
  imports: [DatePipe, Loading, Message, PageHeader, RouterLink, Table, TableScroll],
  host: { class: 'c-page--list' },
  styles: `
    .line { display: flex; flex-wrap: wrap; gap: var(--space-3); align-items: flex-end; margin: 0 0 var(--space-2); }
    .line label { display: grid; gap: var(--space-1); font-weight: 600; font-size: 13px; color: var(--text-muted); }
    .line select { font-weight: 400; color: var(--text); }
    .number { text-align: right; font-variant-numeric: tabular-nums; }
    .broken { color: var(--error-text); white-space: normal; font-weight: 400; }
    th[scope='colgroup'] { padding-top: var(--space-4); color: var(--text-strong); font-weight: 600; border-bottom-color: var(--border); }
    svg.spark { display: block; }
    svg.spark path { fill: none; stroke: var(--data-1); stroke-width: 1.5; }
  `,
  template: `
    <header appPageHeader heading="Data quality">
      <ng-container ngProjectAs="[pageMeta]">
        @if (summary(); as s) {
          <span id="quality-last-run">
            @if (s.last_run; as run) {
              Last run: {{ run.started_at | date: 'medium' }}
              @if (run.state === 'running') {
                (running now).
              } @else if (run.state === 'stopped') {
                (stopped before its end).
              } @else {
                ({{ run.rules }} rules, {{ run.broken ?? 0 }} broken).
              }
            } @else {
              The rules have not run yet. They run every night.
            }
          </span>
        }
      </ng-container>
      @if (mayChange()) {
        <ng-container ngProjectAs="[pageActions]">
          <button type="button" (click)="runNow()" [disabled]="running()">Run the rules now</button>
          <a class="c-btn c-btn--primary" routerLink="/quality/rules/new">New rule</a>
        </ng-container>
      }
    </header>
    <form class="line" aria-label="Choose the organization" (submit)="$event.preventDefault()">
      <label>
        Organization
        <select #org (change)="chooseOrganization(org.value)">
          <option value="" [selected]="!organization()">{{ orgScope.ids().length ? 'All organizations shown' : 'All the organizations you can see' }}</option>
          @for (o of choices(); track o.id) {
            <option [value]="o.id" [selected]="o.id === organization()">{{ o.label }}</option>
          }
        </select>
      </label>
    </form>
    @if (organization()) {
      <p class="hint">The counts of this organization and of the organizations below it.</p>
    }

    @if (loadError(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (rules(); as list) {
      @if (mayChange()) {
        @if (runMessage(); as m) {
          <p appMessage [kind]="m.error ? 'error' : 'success'" [attr.role]="m.error ? 'alert' : 'status'">{{ m.text }}</p>
        }
      }
      @if (list.items.length === 0) {
        <p class="c-empty__text">There is no rule yet.</p>
      } @else {
        <div appTableScroll label="Data quality rules">
        <table appTable id="quality-rules">
          <caption class="visually-hidden">
            Data quality rules by category, with the items each one checked and the items in error at the last run
          </caption>
          <thead>
            <tr>
              <th scope="col">Rule</th>
              <th scope="col" class="number">Items checked</th>
              <th scope="col" class="number">Errors</th>
              <th scope="col" class="number">Percent</th>
              <th scope="col">Last 30 days</th>
            </tr>
          </thead>
          @for (group of categories(); track group.category) {
            <tbody>
              <tr>
                <th scope="colgroup" colspan="5">{{ words(group.category) }}</th>
              </tr>
              @for (r of group.rules; track r.code) {
                <tr>
                  <th scope="row">
                    <a class="c-table__primary" [routerLink]="['/quality/rules', r.code]" [queryParams]="organization() ? { organization: organization() } : {}">{{ r.name }}</a>
                    @if (!r.enabled) {
                      <span class="muted"> (off)</span>
                    }
                    @if (r.state === 'broken') {
                      <div class="broken">Cannot run: {{ problem(r.problem) }}</div>
                    }
                  </th>
                  <td class="number">{{ count(r.checked) }}</td>
                  <td class="number">{{ count(r.errors) }}</td>
                  <td class="number">{{ percent(r.percent) }}</td>
                  <td>
                    @let days = trendOf(r.code);
                    @if (days.length > 0) {
                      <svg class="spark" role="img" [attr.width]="sparkWidth" [attr.height]="sparkHeight" [attr.viewBox]="'0 0 ' + sparkWidth + ' ' + sparkHeight" [attr.aria-label]="trend(days)">
                        <path [attr.d]="spark(days)" />
                      </svg>
                    } @else {
                      <span class="muted">—</span>
                    }
                  </td>
                </tr>
              }
            </tbody>
          }
        </table>
        </div>
      }

      @if (summary()?.organizations; as orgs) {
        <h2>By organization</h2>
        @if (orgs.length === 0) {
          <p class="c-empty__text">No item was checked at the last run.</p>
        } @else {
          <div appTableScroll label="By organization">
          <table appTable id="quality-organizations">
            <caption class="visually-hidden">Item checks and errors per organization at the last run</caption>
            <thead>
              <tr>
                <th scope="col">Organization</th>
                <th scope="col" class="number">Item checks</th>
                <th scope="col" class="number">Errors</th>
                <th scope="col" class="number">Percent</th>
              </tr>
            </thead>
            <tbody>
              @for (o of orgs; track o.id) {
                <tr>
                  <th scope="row">{{ o.name ?? 'An organization you cannot see' }}</th>
                  <td class="number">{{ count(o.checked) }}</td>
                  <td class="number">{{ count(o.errors) }}</td>
                  <td class="number">{{ percent(o.percent) }}</td>
                </tr>
              }
            </tbody>
          </table>
          </div>
          <p class="hint">An item counts once for each rule that checks it.</p>
        }
      }
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class DataQuality {
  private readonly quality = inject(QualityApi);
  /** The organization scope of the top bar (UX plan step U18): the counts and the filter follow it. */
  protected readonly orgScope = inject(OrgScope);
  private readonly api = inject(ApiService);
  private readonly author = inject(Author);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);

  protected readonly words = words;
  protected readonly count = countText;
  protected readonly percent = percentText;
  protected readonly problem = problemText;
  protected readonly trend = trendText;
  protected readonly spark = sparkPath;
  protected readonly sparkWidth = SPARK_WIDTH;
  protected readonly sparkHeight = SPARK_HEIGHT;
  protected readonly mayChange = inject(Rights).isAdmin;

  protected readonly organization = signal<string | null>(null);
  protected readonly organizations = signal<OrganizationChoice[]>([]);
  /** The organizations of the scope, and the one of the address when it is not one of them (a filter is never invisible). */
  protected readonly choices = computed(() =>
    scopedFilterChoices(this.organizations(), this.orgScope.ids(), this.orgScope.sharedIds(), this.organization()),
  );
  protected readonly rules = signal<QualityRuleList | null>(null);
  protected readonly summary = signal<QualitySummary | null>(null);
  protected readonly loadError = signal<string | null>(null);
  protected readonly running = signal(false);
  protected readonly runMessage = signal<{ text: string; error: boolean } | null>(null);
  private latest = 0;

  /** The rules by category, in the order of the server (category, then name). */
  protected readonly categories = computed<CategoryRows[]>(() => {
    const out: CategoryRows[] = [];
    for (const r of this.rules()?.items ?? []) {
      const last = out[out.length - 1];
      if (last && last.category.toLowerCase() === r.category.toLowerCase()) {
        last.rules.push(r);
      } else {
        out.push({ category: r.category, rules: [r] });
      }
    }
    return out;
  });

  private readonly trends = computed(() => new Map((this.summary()?.rules ?? []).map((r) => [r.code, r.trend])));

  constructor() {
    void organizationChoices(this.api).then((list) => this.organizations.set(list));
    this.route.queryParamMap.pipe(takeUntilDestroyed()).subscribe((params) => {
      this.organization.set(organizationOf(params.get('organization')));
      void this.load();
    });
  }

  protected trendOf(code: string): QualityDay[] {
    return this.trends().get(code) ?? [];
  }

  protected chooseOrganization(id: string): void {
    void this.router.navigate([], { relativeTo: this.route, queryParams: { organization: id || null } });
  }

  private async load(): Promise<void> {
    const call = ++this.latest;
    const organization = this.organization();
    this.loadError.set(null);
    try {
      const scope = this.orgScope.query();
      const [rules, summary] = await Promise.all([this.quality.rules(organization, scope), this.quality.summary(organization, TREND_DAYS, scope)]);
      if (call === this.latest) {
        this.rules.set(rules);
        this.summary.set(summary);
      }
    } catch (e) {
      if (call === this.latest) {
        this.rules.set(null);
        this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'The data quality'));
      }
    }
  }

  protected async runNow(): Promise<void> {
    this.running.set(true);
    this.runMessage.set(null);
    try {
      await this.quality.runNow({ actor: this.author.name() });
      this.runMessage.set({ text: 'The rules run in a moment. Reload the page when the run has ended to see the new counts.', error: false });
    } catch (e) {
      this.runMessage.set({ text: refusal(e, 'The run'), error: true });
    } finally {
      this.running.set(false);
    }
  }
}

/** The page of one rule: what it checks, how to fix an item, its error list with the export, and for administrators "Edit" and "Run now". */
@Component({
  selector: 'app-quality-rule',
  imports: [DatePipe, Facts, Loading, Message, PageHeader, Pagination, RouterLink, Section, Table, TableScroll, TableToolbar],
  providers: [FilterData],
  host: { class: 'c-page--list' },
  styles: `
    .line { display: flex; flex-wrap: wrap; gap: var(--space-3); align-items: flex-end; margin: var(--space-2) 0; }
    .line label { display: grid; gap: var(--space-1); font-weight: 600; font-size: 13px; color: var(--text-muted); }
    .line select { font-weight: 400; color: var(--text); }
    .facts { max-width: var(--content-form); }
    code { overflow-wrap: anywhere; }
  `,
  template: `
    @if (loadError(); as message) {
      <header appPageHeader heading="Data quality rule"></header>
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (rule(); as r) {
      <p class="c-back"><a routerLink="/quality" [queryParams]="organization() ? { organization: organization() } : {}">← Data quality</a></p>
      <header appPageHeader [heading]="r.name">
        @if (mayChange()) {
          <ng-container ngProjectAs="[pageActions]">
            <button type="button" (click)="runNow()" [disabled]="running()">Run the rules now</button>
            <a class="c-btn c-btn--primary" [routerLink]="['/quality/rules', r.code, 'edit']">Edit the rule</a>
          </ng-container>
        }
      </header>
      @if (r.state === 'broken') {
        <p appMessage kind="error" role="alert" id="rule-problem">This rule cannot run: {{ problem(r.problem) }} The list below is from an earlier run.</p>
      }
      @if (!r.enabled) {
        <p appMessage role="status">This rule is off: it does not run, and it has no errors.</p>
      }
      @if (runMessage(); as m) {
        <p appMessage [kind]="m.error ? 'error' : 'success'" [attr.role]="m.error ? 'alert' : 'status'">{{ m.text }}</p>
      }
      <dl appFacts>
        <dt>Items checked</dt>
        <dd id="rule-scope">{{ scopeWords() }}</dd>
        <dt>Wrong when</dt>
        <dd id="rule-test">{{ testWords() }}</dd>
        <dt>Category</dt>
        <dd>{{ words(r.category) }}</dd>
        <dt>Severity</dt>
        <dd>{{ severity(r.severity) }}</dd>
        <dt>Changed</dt>
        <dd>{{ r.updated_at | date: 'medium' }} by {{ r.updated_by }}</dd>
      </dl>
      @if (r.description) {
        <section appSection id="fix">
          <h2>How to fix an item</h2>
          <p id="rule-description">{{ r.description }}</p>
        </section>
      }

      <section appSection id="errors">
      <h2>Items in error</h2>
      @if (organization()) {
        <p class="hint">Only the items of the organization chosen on the Data quality page, and of the organizations below it.</p>
      }
      <p id="rule-counts">{{ counts(r.checked, r.errors) }}</p>
      @if (itemsError(); as message) {
        <p appMessage kind="error" role="alert">{{ message }}</p>
      } @else if (page(); as p) {
        @if (p.items.length > 0) {
          <div appTableToolbar>
            <p class="c-table-toolbar__count" aria-live="polite">Showing {{ p.offset + 1 }}–{{ p.offset + p.items.length }} of {{ p.total }}</p>
          </div>
          <div appTableScroll label="Items in error" [top]="p.offset">
          <table appTable id="rule-items">
            <caption class="visually-hidden">Items that break this rule</caption>
            <thead>
              <tr>
                <th scope="col">Name</th>
                <th scope="col">Class</th>
                <th scope="col">Organization</th>
                <th scope="col">Wrong since</th>
              </tr>
            </thead>
            <tbody>
              @for (item of p.items; track item.id) {
                <tr>
                  <th scope="row"><a class="c-truncate c-table__primary" [routerLink]="['/cis', item.id]">{{ item.name }}</a></th>
                  <td>{{ item.class_label }}</td>
                  <td>{{ item.organization.name ?? '—' }}</td>
                  <td>{{ item.since | date: 'yyyy-MM-dd' }}</td>
                </tr>
              }
            </tbody>
          </table>
          </div>
        } @else if (p.offset === 0) {
          <p class="count" aria-live="polite">No item breaks this rule.</p>
        }
        @if (p.total > 0 || p.offset > 0) {
          <!-- The list pages up to an offset of 100,000: no Next past it. -->
          <nav appPagination class="paging" [offset]="p.offset" [limit]="p.limit" [shown]="p.items.length" [total]="p.total" [maxOffset]="maxOffset"></nav>
        }
      } @else {
        <p appLoading>Loading…</p>
      }
      </section>

      @if (!itemsError() && page()) {
        <section appSection id="export">
        <h2>Export</h2>
        <form class="line" aria-label="Export the items in error" (submit)="$event.preventDefault(); download(r)">
          <label>
            Format
            <select #fmt (change)="format.set(fmt.value === 'xlsx' ? 'xlsx' : 'csv')">
              <option value="csv" [selected]="format() === 'csv'">CSV</option>
              <option value="xlsx" [selected]="format() === 'xlsx'">Excel</option>
            </select>
          </label>
          <button type="submit" [disabled]="exporting()">{{ exporting() ? 'Preparing the file…' : 'Download' }}</button>
        </form>
        @if (exportMessage(); as m) {
          <p appMessage [kind]="m.error ? 'error' : 'success'" [attr.role]="m.error ? 'alert' : 'status'">{{ m.text }}</p>
        }
        <p class="hint">Scripts and spreadsheets can fetch the file at this address, with a bearer token:</p>
        <p><code>{{ address(r) }}</code></p>
        </section>
      }
    } @else {
      <header appPageHeader heading="Data quality rule"></header>
      <p appLoading>Loading…</p>
    }
  `,
})
export class QualityRulePage {
  private readonly quality = inject(QualityApi);
  /** The organization scope of the top bar (UX plan step U18): the counts, the items and the export follow it. */
  private readonly orgScope = inject(OrgScope);
  private readonly data = inject(FilterData);
  private readonly author = inject(Author);

  protected readonly words = words;
  protected readonly problem = problemText;
  protected readonly severity = severityText;
  protected readonly counts = countsSentence;
  protected readonly maxOffset = MAX_OFFSET;
  protected readonly mayChange = inject(Rights).isAdmin;

  protected readonly rule = signal<QualityRule | null>(null);
  protected readonly page = signal<QualityFindingPage | null>(null);
  protected readonly organization = signal<string | null>(null);
  protected readonly loadError = signal<string | null>(null);
  protected readonly itemsError = signal<string | null>(null);
  protected readonly running = signal(false);
  protected readonly runMessage = signal<{ text: string; error: boolean } | null>(null);
  protected readonly format = signal<NonNullable<QualityExportOptions['format']>>('csv');
  protected readonly exporting = signal(false);
  protected readonly exportMessage = signal<{ text: string; error: boolean } | null>(null);
  private code = '';
  private latest = 0;
  /** The address last read: the route gives the same one twice at the start (its parameters and its query). */
  private lastAddress = '';
  /** The scope the rule was read for. */
  private scopeKey = '';

  /** The items the rule checks, in words. */
  protected readonly scopeWords = computed(() => {
    const r = this.rule();
    if (!r) {
      return '';
    }
    const state = fromQuery(r.scope as SearchQuery);
    return sentence(state, this.data.names(state.root, this.data.contexts(state.root, state.cls)));
  });

  /** When an item is wrong, in words. */
  protected readonly testWords = computed(() => {
    const r = this.rule();
    if (!r) {
      return '';
    }
    const cls = typeof r.scope['class'] === 'string' ? r.scope['class'] : '';
    const root = fromQuery({ v: 1, where: r.test as Condition }).root;
    const what = conditionWords(root, this.data.names(root, this.data.contexts(root, cls)));
    return r.test_finds === 'errors' ? `The item matches: ${what}.` : `The item does not match: ${what}.`;
  });

  constructor() {
    // The fields of the classes the rule names, and the names of the people and teams: for the words of the rule.
    effect(() => {
      const r = this.rule();
      if (r) {
        const scope = fromQuery(r.scope as SearchQuery);
        const test = fromQuery({ v: 1, where: r.test as Condition }).root;
        untracked(() => {
          this.data.loadFieldsOf(scope.root, scope.cls);
          this.data.loadFieldsOf(test, scope.cls);
          this.data.loadParties(scope.root);
          this.data.loadParties(test);
        });
      }
    });
    const route = inject(ActivatedRoute);
    route.queryParamMap.pipe(takeUntilDestroyed()).subscribe(() => this.open(route));
    route.paramMap.pipe(takeUntilDestroyed()).subscribe(() => this.open(route));
  }

  /** Read the rule and its list for the address; the rule only when its code or the organization changed. */
  private open(route: ActivatedRoute): void {
    const code = route.snapshot.paramMap.get('code') ?? '';
    const organization = organizationOf(route.snapshot.queryParamMap.get('organization'));
    const offset = Number(route.snapshot.queryParamMap.get('offset') ?? 0);
    const scope = this.orgScope.query();
    const address = `${code} ${organization} ${offset} ${scope ?? ''}`;
    if (address === this.lastAddress) {
      return;
    }
    this.lastAddress = address;
    if (code !== this.code || organization !== this.organization() || `${scope ?? ''}` !== this.scopeKey) {
      this.code = code;
      this.organization.set(organization);
      this.scopeKey = `${scope ?? ''}`;
      this.rule.set(null);
      this.loadError.set(null);
      this.quality.rule(code, organization, scope).then(
        (r) => {
          if (this.code === code) {
            this.rule.set(r);
          }
        },
        (e) => this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'The data quality rule')),
      );
    }
    void this.loadItems(Number.isInteger(offset) && offset > 0 ? Math.min(offset, MAX_OFFSET) : 0);
  }

  private async loadItems(offset: number): Promise<void> {
    const call = ++this.latest;
    this.itemsError.set(null);
    this.page.set(null);
    try {
      const page = await this.quality.items(this.code, this.organization(), PAGE_SIZE, offset, this.orgScope.query());
      if (call === this.latest) {
        this.page.set(page);
      }
    } catch (e) {
      if (call === this.latest) {
        this.itemsError.set(errorText(e instanceof ApiError ? e.status : null, 'The items in error'));
      }
    }
  }

  protected address(r: QualityRule): string {
    const org = this.organization();
    const scope = (this.orgScope.query() ?? []).map((id) => `&scope=${id}`).join('');
    return `${location.origin}/quality-rules/${r.code}/export?format=${this.format()}${org ? `&organization=${org}` : ''}${scope}`;
  }

  protected async runNow(): Promise<void> {
    this.running.set(true);
    this.runMessage.set(null);
    try {
      await this.quality.runNow({ actor: this.author.name() });
      this.runMessage.set({ text: 'The rules run in a moment. Reload the page when the run has ended to see the new list.', error: false });
    } catch (e) {
      this.runMessage.set({ text: refusal(e, 'The run'), error: true });
    } finally {
      this.running.set(false);
    }
  }

  protected async download(r: QualityRule): Promise<void> {
    if (this.exporting()) {
      return;
    }
    this.exporting.set(true);
    this.exportMessage.set(null);
    try {
      const org = this.organization();
      const scope = this.orgScope.query();
      const file = await this.quality.exportFile(r.code, { format: this.format(), ...(org ? { organization: org } : {}), ...(scope ? { scope } : {}) });
      saveFile(file.blob, file.name);
      this.exportMessage.set({ text: `Downloaded ${file.name}.`, error: false });
    } catch (e) {
      const text =
        e instanceof ApiError && e.status === 429 ? 'Other exports are running. Try again in a moment.' : refusal(e, 'The file');
      this.exportMessage.set({ text, error: true });
    } finally {
      this.exporting.set(false);
    }
  }
}
