import { DatePipe } from '@angular/common';
import { Component, DestroyRef, ElementRef, computed, inject, linkedSignal, signal } from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { Title } from '@angular/platform-browser';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { Decision, ExposedItem, Feed, FeedDate, FeedRange, FeedStatement, RankedVulnerability, Trend, UnknownVulnerability, VulnerabilityDetail, VulnerabilityPage } from './api';
import { utcText } from './feed-line';
import { ApiError, ApiService } from './api.service';
import { Auth } from './auth';
import { FeedLine } from './feed-line';
import { FeedsApi } from './feeds-api';
import { OrgScope, scopedFilterChoices } from './org-scope';
import { profilesOf } from './profile';
import { FILTER_KEYS, ItemsScope, Params, QUICK_FILTERS, QuickFilter, defaultScope, moreCount, moreOf, quickOn, rankedQueryOf, scopeOf } from './vuln-filters';
import { LESS_EXACT, errorText } from './format';
import { OrganizationChoice, organizationChoices } from './party';
import { CvePatches } from './cve-patches';
import { exportFileName, exposedCsv, fixLines, fixText, ownersCsv } from './cve-export';
import { saveFile } from './search-api';
import { DecisionForm, DecisionHistory, decisionText } from './vuln-decisions';
import { VulnTrend } from './vuln-trend';
import { DetailLayout } from './ui/detail-layout';
import { Facts } from './ui/facts';
import { Loading } from './ui/loading';
import { Menu, MenuItem } from './ui/menu';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Pagination } from './ui/pagination';
import { PrintLine } from './ui/print-line';
import { Section } from './ui/section';
import { Crit, Pill } from './ui/status';
import { Table, TableScroll } from './ui/table';
import { TableToolbar } from './ui/table-toolbar';
import { DecisionFilter, Level, OrganizationFilter, SeverityLevel, VulnerabilitiesApi, filterKey } from './vulnerabilities-api';
import { debounced, whenDrawn } from './ui/later';

// The CVE pages (ADR 0043): the vulnerabilities of the items the user may read, ranked by business impact, with the
// open exposures over time, and the page of one vulnerability, with the decisions on it (ADR 0045). Both are loaded
// on first use, from this one file.

const PAGE_SIZE = 50;
/** The page size of an export: the most the API gives. */
const EXPORT_PAGE = 500;
const LEVELS: readonly Level[] = ['critical', 'high', 'medium', 'low'];
const SEVERITIES: readonly SeverityLevel[] = ['critical', 'high', 'medium', 'low', 'none'];

/** `critical` → `Critical`. */
export function levelWord(level: string | null | undefined): string {
  return level ? level[0].toUpperCase() + level.slice(1) : '';
}

/** "Critical, 9.8", "High", "9.8", or "Not given". */
export function scoreText(v: { severity: string | null; cvss_score: number | null }): string {
  const score = v.cvss_score === null ? '' : v.cvss_score.toFixed(1);
  return [levelWord(v.severity), score].filter((s) => s).join(', ') || 'Not given';
}

/** The EPSS score as a percentage: "94 %", "1.4 %", or "" when not known. */
export function epssPercent(score: number | null): string {
  if (score === null) return '';
  const pct = score * 100;
  return `${pct >= 10 ? pct.toFixed(0) : pct.toFixed(1)} %`;
}

/**
 * The criticality that gives the rank, in words: "Reaches a critical business service.", "Reaches an item of critical
 * criticality and a high business service.", "Reaches an item of high criticality.", or "Reaches no item with a
 * criticality." The rank follows `reach` (every item reached, services included), so a less critical service is named
 * after it, never in its place.
 */
export function reachText(reach: string | null, service: string | null): string {
  if (!reach) return 'Reaches no item with a criticality.';
  if (service === reach) return `Reaches a ${service} business service.`;
  return service ? `Reaches an item of ${reach} criticality and a ${service} business service.` : `Reaches an item of ${reach} criticality.`;
}

/** What an exposed item reaches, for its row: "A critical business service", "High", or "No criticality". */
export function reachWord(e: Pick<ExposedItem, 'reach_criticality' | 'service_criticality'>): string {
  if (!e.reach_criticality) return 'No criticality';
  return e.service_criticality === e.reach_criticality ? `A ${e.service_criticality} business service` : levelWord(e.reach_criticality);
}

/** "12 items.", "1 item, 1 to check.", "3 items, 2 with an accepted risk or a mitigation." */
export function itemsText(items: number, toCheck: number, accepted = 0): string {
  const parts = [`${items} item${items === 1 ? '' : 's'}`];
  if (toCheck > 0) parts.push(`${toCheck} to check`);
  if (accepted > 0) parts.push(`${accepted} with an accepted risk or a mitigation`);
  return `${parts.join(', ')}.`;
}

/** Why a vulnerability has its place, in words: "Known exploited. Reaches a critical business service. 12 items." */
export function whyText(v: RankedVulnerability): string {
  return [v.kev_added ? 'Known exploited.' : '', reachText(v.reach_criticality, v.service_criticality), itemsText(v.items, v.to_check, v.accepted)]
    .filter((s) => s)
    .join(' ');
}

/** An interval of versions in words: "from 2.13.0, before 2.15.0", "up to 2.1.0", "every version". */
export function rangeText(r: FeedRange): string {
  const from = r.introduced && r.introduced !== '0' ? `from ${r.introduced}` : '';
  const to = r.fixed ? `before ${r.fixed}` : r.last_affected ? `up to ${r.last_affected}` : '';
  return [from, to].filter((s) => s).join(', ') || 'every version';
}

/** What a statement of a feed names: "log4j-core (Maven, org.apache.logging.log4j)", or the CPE product. */
export function statementPackage(s: FeedStatement): string {
  if (s.name) {
    const where = [s.ecosystem, s.namespace, s.distro].filter((x) => x).join(', ');
    return where ? `${s.name} (${where})` : s.name;
  }
  return [s.cpe_vendor, s.cpe_product].filter((x) => x).join(' ');
}

/** The versions a statement names, in words; "not affected" when a vendor says so. */
export function statementVersions(s: FeedStatement): string {
  if (s.status === 'not_affected') return 'Not affected, says the vendor';
  return s.ranges.length === 0 ? 'Every version (no range given)' : s.ranges.map(rangeText).join('; ');
}

/** The versions of an exposed item in words: "log4j-core 2.14.1, fixed in 2.15.0". */
export function exposedVersions(e: ExposedItem): string[] {
  return e.reasons.map((r) => {
    const name = r.purl.replace(/^pkg:[^/]+\//, '').replace(/^.*\//, '');
    const what = `${name} ${r.version ?? '(no version given)'}`;
    const text =
      r.result === 'to_check' ? `${what}, to check` : r.fixed_version ? `${what}, fixed in ${r.fixed_version}` : `${what}, no fixed version known`;
    return r.exact ? text : `${text} (${LESS_EXACT})`;
  });
}

/** "Olivia Owner (Owner)", or "" when the item has no contact. */
export function contactText(e: ExposedItem): string {
  return e.contact ? `${e.contact.name} (${e.contact.role_label})` : '';
}

/** "OSV, Maven: data of 2026-12-10; ...". */
/** Under "no feed knows this vulnerability": when each feed that is on last imported. Null when the answer has no feeds. */
export function freshnessText(body: unknown): string | null {
  const feeds = (body as Partial<UnknownVulnerability> | null)?.feeds;
  if (!Array.isArray(feeds)) return null;
  if (feeds.length === 0) return 'No vulnerability feed is on.';
  const parts = feeds.map((f) => `${f.label} ${f.last_success_at ? `last imported ${utcText(f.last_success_at)}` : 'never imported'}`);
  return `Vulnerability data: ${parts.join('; ')}. A new vulnerability may not be in the data yet; check the number too.`;
}

export function feedDates(feeds: FeedDate[]): string {
  return feeds.map((f) => `${f.label}: ${f.data_date ? `data of ${f.data_date.slice(0, 10)}` : 'no data yet'}`).join('; ');
}





/** The decision of an exposed item in words, or "" when none applies. */
export function exposedDecision(e: ExposedItem): string {
  return e.decision ? decisionText(e.decision) : '';
}

/** "2 items decided not affected or false positive are not listed.", or "" when there is none. */
export function dismissedText(n: number | undefined): string {
  if (!n) return '';
  return n === 1 ? '1 item decided not affected or false positive is not listed.' : `${n} items decided not affected or false positive are not listed.`;
}

/** The organization filter of the query string (`organization`, `sub=no`), with the scope of the top bar. */
function filterOf(params: { get(name: string): string | null }, scope: readonly string[] = []): OrganizationFilter {
  const organization = params.get('organization') ?? '';
  return {
    ...(organization ? { organization, subOrganizations: params.get('sub') !== 'no' } : {}),
    ...(scope.length ? { scope } : {}),
  };
}

/**
 * The Vulnerabilities page (`/vulnerabilities`), a triage list (UX plan step U14): the vulnerabilities of the items the
 * user may read (an editor: their own items first), most urgent first: known exploited, then the business
 * criticality they reach, then EPSS, CVSS and the number of items. Each row says why. Four quick filters are plain
 * toggles; the others are behind "More filters". Every filter is in the address (`vuln-filters.ts`).
 */
@Component({
  selector: 'app-vulnerabilities',
  imports: [DatePipe, RouterLink, FeedLine, Loading, Message, PageHeader, Pagination, Section, Table, TableScroll, TableToolbar, VulnTrend],
  host: { class: 'c-page--list' },
  styles: `
    .c-vulns .filters { margin: 0 0 var(--space-2); }
    .c-vulns__quick { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2) var(--space-4); margin: 0 0 var(--space-2); }
    .c-vulns__more { margin: 0 0 var(--space-3); }
    .c-vulns__more > summary { cursor: pointer; width: max-content; }
    .c-vulns__more .filters { margin: var(--space-2) 0 0; }
    .c-vulns__more input[type='number'] { width: 8ch; }
    .c-vulns__summary { display: block; max-width: 60ch; white-space: normal; font-weight: 400; }
    .c-vulns__note { margin: var(--space-2) 0 0; }
  `,
  template: `
    <header appPageHeader heading="Vulnerabilities">
      <ng-container ngProjectAs="[pageMeta]">
        <span>{{ scope() === 'mine' ? 'On your items' : 'On the items you may read' }}. Known exploited first, then by the business criticality they reach, the EPSS score, the CVSS score and the number of items.</span>
      </ng-container>
      <app-feed-line prefix="vulns-feeds" />
    </header>
    <div class="c-vulns">
      <div class="filters" role="search" aria-label="Filter the vulnerabilities">
        <label>
          Search
          <input type="search" #search [value]="q()" (input)="onSearch(search.value)" placeholder="CVE id or words" />
        </label>
        @if (signedIn()) {
          <label>
            Items
            <select id="vuln-items" #scopeChoice (change)="setScope(scopeChoice.value)">
              <option value="all" [selected]="scope() === 'all'">All the items you may read</option>
              <option value="mine" [selected]="scope() === 'mine'">My items</option>
            </select>
          </label>
        }
      </div>
      <div class="c-vulns__quick" role="group" aria-label="Quick filters" id="vuln-quick">
        @for (f of quick; track f.id) {
          <label class="check" [title]="f.about">
            <input type="checkbox" [id]="'quick-' + f.id" [checked]="quickOn(f)" (change)="toggle(f, $any($event.target).checked)" />
            {{ f.label }}
          </label>
        }
      </div>
      <details class="c-vulns__more" id="vuln-more" [open]="moreOpen()" (toggle)="onMoreToggle($any($event.target).open)">
        <summary>More filters{{ moreCount() ? ' (' + moreCount() + ')' : '' }}</summary>
        <div class="filters" role="group" aria-label="More filters">
          @if (filterChoices().length > 1 || more().organization) {
            <label>
              Organization
              <select #org (change)="go({ organization: org.value || null, sub: null })">
                <option value="" [selected]="!more().organization">{{ orgScope.ids().length ? 'All organizations shown' : 'All organizations' }}</option>
                @for (o of filterChoices(); track o.id) {
                  <option [value]="o.id" [selected]="o.id === more().organization">{{ o.label }}</option>
                }
              </select>
            </label>
            @if (more().organization) {
              <label class="check">
                <input type="checkbox" #sub [checked]="more().withSubs" (change)="go({ sub: sub.checked ? null : 'no' })" />
                Include sub-organizations
              </label>
            }
          }
          <label>
            Severity
            <select #sev (change)="go({ severity: sev.value || null })">
              <option value="" [selected]="!more().severity">Any severity</option>
              @for (s of severities; track s) {
                <option [value]="s" [selected]="s === more().severity">{{ word(s) }}</option>
              }
            </select>
          </label>
          <label>
            Reaches at least
            <select #crit (change)="go({ criticality: crit.value || null })">
              <option value="" [selected]="!more().criticality">Any criticality</option>
              @for (c of levels; track c) {
                <option [value]="c" [selected]="c === more().criticality">{{ word(c) }}</option>
              }
            </select>
          </label>
          <label>
            EPSS from (%)
            <input type="number" min="0" max="100" step="1" id="vuln-epss-min" #emin [value]="more().epssMin ?? ''" (change)="go({ epss_min: emin.value || null })" />
          </label>
          <label>
            EPSS to (%)
            <input type="number" min="0" max="100" step="1" id="vuln-epss-max" #emax [value]="more().epssMax ?? ''" (change)="go({ epss_max: emax.value || null })" />
          </label>
          <label>
            Feed
            <select id="vuln-feed" #fd (change)="go({ feed: fd.value || null })">
              <option value="" [selected]="!more().feed">Any feed</option>
              @for (f of feedChoices(); track f.code) {
                <option [value]="f.code" [selected]="f.code === more().feed">{{ f.label }}</option>
              }
            </select>
          </label>
          <label>
            Show
            <select #st (change)="go({ status: st.value === 'all' ? null : st.value })">
              <option value="all" [selected]="more().status === 'all'">All exposures</option>
              <option value="affected" [selected]="more().status === 'affected'">Affected versions only</option>
              <option value="to_check" [selected]="more().status === 'to_check'">Versions to check only</option>
              <option value="exact" [selected]="more().status === 'exact'">Without less exact matches (CPE)</option>
            </select>
          </label>
          <label>
            Decisions
            <select #dc (change)="go({ decision: dc.value === 'open' ? null : dc.value })">
              <option value="open" [selected]="more().decision === 'open'">Without not affected and false positives</option>
              <option value="dismissed" [selected]="more().decision === 'dismissed'">Only not affected and false positives</option>
              <option value="all" [selected]="more().decision === 'all'">All</option>
            </select>
          </label>
        </div>
        <p class="muted">To find the items that have a package (for example log4j-core below 2.17.0), use <a routerLink="/software">Software</a>.</p>
      </details>
      @if (error(); as message) {
        <p appMessage kind="error" role="alert">{{ message }}</p>
      } @else if (page(); as p) {
        <div appTableToolbar [density]="p.items.length > 0">
          <p class="c-table-toolbar__count" aria-live="polite">
            @if (p.total === 0) {
              {{ scope() === 'mine' ? 'No vulnerability matches on your items.' : 'No vulnerability matches on the items you may read.' }}
            } @else {
              Showing {{ p.offset + 1 }}–{{ p.offset + p.items.length }} of {{ p.total }}, on {{ p.items_exposed }} item{{ p.items_exposed === 1 ? '' : 's' }}
            }
          </p>
          @if (anyFilter()) {
            <a [routerLink]="[]" [queryParams]="cleared()" queryParamsHandling="merge" id="vuln-clear">Clear the filters</a>
          }
        </div>
        @if (p.items.length > 0) {
          <div appTableScroll label="Ranked vulnerabilities" [top]="p.offset">
            <table appTable id="vulnerability-list">
              <caption class="visually-hidden">Vulnerabilities, most urgent first</caption>
              <thead>
                <tr>
                  <th scope="col">Vulnerability</th>
                  <th scope="col">Why it is here</th>
                  <th scope="col">Severity</th>
                  <th scope="col" class="is-num">EPSS</th>
                </tr>
              </thead>
              <tbody>
                @for (v of p.items; track v.code) {
                  <tr>
                    <th scope="row" class="is-wrap">
                      <a class="u-mono" [routerLink]="['/vulnerabilities', v.code]" [queryParams]="orgParams()">{{ v.code }}</a>
                      @if (v.summary) {
                        <span class="muted c-vulns__summary">{{ v.summary }}</span>
                      }
                    </th>
                    <td class="is-wrap">{{ why(v) }}</td>
                    <td>{{ score(v) }}</td>
                    <td class="is-num">{{ epss(v.epss_score) }}</td>
                  </tr>
                }
              </tbody>
            </table>
          </div>
        }
        <nav appPagination [offset]="p.offset" [limit]="p.limit" [shown]="p.items.length" [total]="p.total"></nav>
        <p class="muted c-vulns__note">
          {{ feeds(p.feeds) }}.
          @if (p.reach_computed_at) {
            What each item reaches was computed on {{ p.reach_computed_at | date: 'yyyy-MM-dd HH:mm' : 'UTC' }} UTC.
          }
        </p>
      } @else {
        <p appLoading>Loading…</p>
      }
    </div>
    <section appSection id="trend">
      <h2>Open exposures over time</h2>
      <p class="muted">Pairs of item and vulnerability open at the end of each day (UTC), for the organization chosen in the filters, on every item you may read. Not affected and false positives are not counted.</p>
      @if (trendError(); as message) {
        <p appMessage kind="error" role="alert">{{ message }}</p>
      } @else if (trend(); as t) {
        <app-vuln-trend [days]="t.days" />
      } @else {
        <p appLoading>Loading…</p>
      }
    </section>
  `,
})
export class Vulnerabilities {
  private readonly api = inject(VulnerabilitiesApi);
  private readonly feedsApi = inject(FeedsApi);
  private readonly cmdb = inject(ApiService);
  /** The organization scope of the top bar (UX plan step U18): the list, the trend and the filter follow it. */
  protected readonly orgScope = inject(OrgScope);
  private readonly auth = inject(Auth);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);

  private readonly params = toSignal(this.route.queryParamMap, { requireSync: true });
  private readonly profiles = computed(() => profilesOf(this.auth.mode(), this.auth.user()?.roles));
  /** With sign-in off there is no person, so no "My items". */
  protected readonly signedIn = computed(() => this.auth.mode() === 'oidc');
  protected readonly q = computed(() => this.params().get('q') ?? '');
  protected readonly scope = computed<ItemsScope>(() => (this.signedIn() ? scopeOf(this.params(), this.profiles()) : 'all'));
  protected readonly more = computed(() => moreOf(this.params()));
  protected readonly moreCount = computed(() => moreCount(this.more()));
  /** "More filters" is open when it holds a choice, and stays as the person leaves it. */
  protected readonly moreOpen = linkedSignal<number, boolean>({
    source: () => this.moreCount(),
    computation: (count, previous) => count > 0 || previous?.value === true,
  });
  protected readonly anyFilter = computed(() => FILTER_KEYS.some((k) => this.params().get(k) !== null));
  protected readonly quick = QUICK_FILTERS;
  protected readonly page = signal<VulnerabilityPage | null>(null);
  protected readonly trend = signal<Trend | null>(null);
  protected readonly trendError = signal<string | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly orgChoices = signal<OrganizationChoice[]>([]);
  /** The feeds that name packages (not the lists of known exploited CVEs and of EPSS scores), for the filter "Feed". */
  protected readonly feedChoices = signal<Feed[]>([]);
  /** A filter in the URL is always shown, even when it names an organization that is not in the list. */
  protected readonly filterChoices = computed<OrganizationChoice[]>(() =>
    scopedFilterChoices(this.orgChoices(), this.orgScope.ids(), this.orgScope.sharedIds(), this.more().organization),
  );
  /** The organization filter, carried to the page of a vulnerability. */
  protected readonly orgParams = computed(() => {
    const m = this.more();
    return m.organization ? { organization: m.organization, sub: m.withSubs ? null : 'no' } : {};
  });
  protected readonly levels = LEVELS;
  protected readonly severities = SEVERITIES;
  protected readonly word = levelWord;
  protected readonly why = whyText;
  protected readonly score = scoreText;
  protected readonly epss = epssPercent;
  protected readonly feeds = feedDates;
  private latest = 0;
  private trendTicket = 0;
  /** The organization filter the trend was loaded for: the trend follows only that filter. */
  private trendKey: string | null = null;
  private readonly typing = debounced(250);

  constructor() {
    void organizationChoices(this.cmdb).then((choices) => this.orgChoices.set(choices));
    this.feedsApi.feeds().then(
      (list) => this.feedChoices.set(list.filter((f) => f.kind !== 'kev' && f.kind !== 'epss')),
      () => this.feedChoices.set([]),
    );
    this.route.queryParamMap.pipe(takeUntilDestroyed()).subscribe((params) => {
      const offset = Number(params.get('offset') ?? 0);
      void this.load(params, Number.isInteger(offset) && offset > 0 ? offset : 0);
      void this.loadTrend();
    });
  }

  protected quickOn(f: QuickFilter): boolean {
    return quickOn(this.params(), f);
  }

  protected toggle(f: QuickFilter, on: boolean): void {
    void this.go({ [f.key]: on ? f.on : null });
  }

  /** The items of the list; the default of the profile leaves the address bare. */
  protected setScope(value: string): void {
    const scope: ItemsScope = value === 'mine' ? 'mine' : 'all';
    void this.go({ items: scope === defaultScope(this.profiles()) ? null : scope });
  }

  protected onMoreToggle(open: boolean): void {
    this.moreOpen.set(open);
  }

  /** Every filter off; the items of the list stay. */
  /** "Clear the filters": every filter, and the page, back to the first one. */
  protected cleared(): Record<string, null> {
    return { ...Object.fromEntries(FILTER_KEYS.map((k) => [k, null])), offset: null };
  }

  protected onSearch(value: string): void {
    this.typing.run(() => void this.go({ q: value.trim() || null }));
  }

  /** A new filter: back to the first page. */
  protected go(params: Record<string, string | null>): Promise<boolean> {
    return this.router.navigate([], { relativeTo: this.route, queryParams: { ...params, offset: null }, queryParamsHandling: 'merge' });
  }

  private async load(params: Params, offset: number): Promise<void> {
    const ticket = ++this.latest;
    try {
      const page = await this.api.ranked({
        ...rankedQueryOf(params, this.profiles(), new Date(), this.signedIn()),
        scope: this.orgScope.query(),
        q: params.get('q') ?? '',
        limit: PAGE_SIZE,
        offset,
      });
      if (ticket !== this.latest) return;
      this.page.set(page);
      this.error.set(null);
    } catch (e) {
      if (ticket !== this.latest) return;
      this.page.set(null);
      this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The list of vulnerabilities'));
    }
  }

  /** The trend of the organization filter; loaded again only when that filter changes. */
  private async loadTrend(): Promise<void> {
    const m = moreOf(this.route.snapshot.queryParamMap);
    const filter: OrganizationFilter = { organization: m.organization || undefined, subOrganizations: m.withSubs, scope: this.orgScope.query() };
    const key = filterKey(filter);
    if (key === this.trendKey) return;
    this.trendKey = key;
    const ticket = ++this.trendTicket;
    try {
      const trend = await this.api.trend(filter);
      if (ticket !== this.trendTicket) return;
      this.trend.set(trend);
      this.trendError.set(null);
    } catch (e) {
      if (ticket !== this.trendTicket) return;
      this.trend.set(null);
      this.trendKey = null;
      this.trendError.set(errorText(e instanceof ApiError ? e.status : null, 'The open exposures over time'));
    }
  }
}

/**
 * The page of one vulnerability (`/vulnerabilities/CVE-...`): its record, why it ranks where it does, the business
 * services at risk, the exposed items with their owner and the fixed version, and what each feed says.
 */
@Component({
  selector: 'app-cve-detail',
  imports: [DatePipe, RouterLink, Crit, DetailLayout, Facts, FeedLine, Loading, Menu, MenuItem, Message, PageHeader, Pill, PrintLine, Section, Table, TableScroll, DecisionForm, DecisionHistory, CvePatches],
  host: { class: 'c-page--detail' },
  styles: `
    .c-cve__summary { margin: 0 0 var(--space-2); max-width: 80ch; }
    .c-cve__filter { display: flex; flex-wrap: wrap; gap: var(--space-2) var(--space-4); margin: 0 0 var(--space-2); }
    .c-cve__why { margin: 0 0 var(--space-6); font-size: 16px; line-height: 24px; font-weight: 600; color: var(--text-strong); }
    .c-cve__owners { margin: 0; padding: 0; list-style: none; }
    .c-cve__show { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); margin: 0 0 var(--space-2); }
    .c-cve__more { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-3); margin: var(--space-2) 0; }
    .c-cve .c-table td.c-cve__versions { white-space: normal; min-width: 20ch; }
    .c-cve .c-table td.c-cve__wrap { white-space: normal; min-width: 12ch; }
    .c-cve__choose input { min-width: 0; }
    .c-cve > .c-detail + .c-section { margin-top: var(--space-8); }
    .c-cve__fixes { margin: 0 0 var(--space-2); padding-left: var(--space-5); }
    .c-cve__fold { margin: var(--space-4) 0 0; }
    .c-cve__fold > summary { cursor: pointer; width: max-content; font-weight: 600; color: var(--text-strong); }
    .c-cve__fold > .c-section { margin-top: var(--space-2); }
    @media print {
      .c-cve__fold > summary { list-style: none; }
      .c-cve__choose, .c-cve__show, .c-cve__more, .c-cve__filter a { display: none !important; }
      .c-cve__why { margin-bottom: var(--space-4); }
      .c-cve > .c-detail + .c-section { margin-top: var(--space-6); }
    }
  `,
  template: `
    <p appPrintLine></p>
    <p class="c-back"><a routerLink="/vulnerabilities" [queryParams]="backParams()">← All vulnerabilities</a></p>
    @if (error(); as message) {
      <header appPageHeader [heading]="code()"></header>
      <p appMessage kind="error" role="alert">{{ message }}</p>
      @if (freshness(); as text) {
        <p class="muted" id="cve-unknown-feeds">{{ text }}</p>
      }
    } @else if (detail(); as d) {
      <header appPageHeader [heading]="d.code">
        <ng-container ngProjectAs="[pageMeta]">
          @if (d.exposed_items > 0) {
            <span appPill>{{ d.exposed_items === 1 ? '1 item affected' : d.exposed_items + ' items affected' }}</span>
          }
          <span>Severity: {{ score(d) }}</span>
          @if (d.kev_added) {
            <span>Known exploited</span>
          }
        </ng-container>
        <ng-container ngProjectAs="[pageActions]">
          <button type="button" id="print-cve" (click)="print()">Print</button>
          <app-menu id="cve-more" label="More">
            <button appMenuItem type="button" id="export-exposed" (click)="exportExposed()">Export the exposed items</button>
            <button appMenuItem type="button" id="export-owners" (click)="exportOwners()">Export the owners</button>
          </app-menu>
        </ng-container>
        <app-feed-line prefix="cve-feeds" />
      </header>
      @if (exportError(); as message) {
        <p appMessage kind="error" role="alert" id="export-error">{{ message }}</p>
      }
      <div class="c-cve">
        @if (d.summary) {
          <p class="c-cve__summary">{{ d.summary }}</p>
        }
        @if (filter().organization) {
          <p class="c-cve__filter" id="organization-filter">
            <span>Only the items of the organization you chose.</span>
            <a [routerLink]="[]" [queryParams]="{ organization: null, sub: null }" queryParamsHandling="merge">Show every organization</a>
          </p>
        }
        <p id="vulnerability-why" class="c-cve__why">{{ why(d) }}</p>
        <div appDetailLayout>
          <aside class="c-detail__side" aria-label="Key facts">
            <dl appFacts [stack]="true">
              <dt>Severity</dt>
              <dd>{{ score(d) }}</dd>
              @if (d.cvss_vector) {
                <dt>CVSS vector</dt>
                <dd class="u-mono">{{ d.cvss_vector }}</dd>
              }
              <dt>Known exploited</dt>
              <dd>
                @if (d.kev_added) {
                  Since {{ d.kev_added }}{{ d.kev_due ? ', fix due ' + d.kev_due : '' }}{{ d.kev_ransomware ? ', used by ransomware' : '' }}
                } @else {
                  Not in the CISA list
                }
              </dd>
              <dt>EPSS</dt>
              <dd>{{ d.epss_score === null ? 'Not known' : epss(d.epss_score) + (d.epss_as_of ? ' on ' + d.epss_as_of : '') }}</dd>
              @if (d.published) {
                <dt>Published</dt>
                <dd>{{ d.published | date: 'yyyy-MM-dd' : 'UTC' }}</dd>
              }
              @if (d.aliases.length > 0) {
                <dt>Also known as</dt>
                <dd class="u-mono">{{ d.aliases.join(', ') }}</dd>
              }
              @if (d.withdrawn) {
                <dt>Withdrawn</dt>
                <dd>The feeds took it back.</dd>
              }
              <dt>Owners of the exposed items</dt>
              <dd id="exposed-owners">
                @if (owners().length === 0) {
                  <span class="c-facts__empty">None named</span>
                } @else {
                  <ul class="c-cve__owners">
                    @for (o of owners(); track o) {
                      <li>{{ o }}</li>
                    }
                  </ul>
                }
              </dd>
            </dl>
          </aside>
          <div class="c-detail__main">
            <section appSection id="at-risk">
              <h2>Business services at risk</h2>
              @if (d.services.length === 0) {
                <p class="muted">No business service you may read depends on the exposed items.</p>
              } @else {
                <div appTableScroll label="Business services at risk">
                  <table appTable id="services-at-risk">
                    <caption class="visually-hidden">Business services that the failure of the exposed items impacts</caption>
                    <thead>
                      <tr>
                        <th scope="col">Business service</th>
                        <th scope="col">Criticality</th>
                        <th scope="col">Organization</th>
                        <th scope="col" class="is-num">Steps from an exposed item</th>
                      </tr>
                    </thead>
                    <tbody>
                      @for (s of d.services; track s.id) {
                        <tr>
                          <th scope="row"><a [routerLink]="['/cis', s.id]" [queryParams]="{ tab: 'security' }">{{ s.name }}</a></th>
                          <td><span [appCrit]="s.criticality"></span></td>
                          <td>{{ s.organization_name ?? '—' }}</td>
                          <td class="is-num">{{ s.depth === 0 ? 'Exposed itself' : s.depth }}</td>
                        </tr>
                      }
                    </tbody>
                  </table>
                </div>
                @if (d.services_total > d.services.length) {
                  <p class="muted">{{ d.services.length }} of {{ d.services_total }} business services, the most critical first.</p>
                }
              }
              @if (d.hidden > 0) {
                <p class="muted" id="hidden-items">
                  {{ d.hidden }} other impacted item{{ d.hidden === 1 ? ' belongs' : 's belong' }} to organizations you may not read. They are not counted in the criticality.
                </p>
              }
            </section>
          </div>
        </div>

        <section appSection id="exposed">
          <h2>Exposed items</h2>
          <form class="c-cve__show" aria-label="Which exposed items" (submit)="$event.preventDefault()">
            <label for="exposed-decision">Show</label>
            <select id="exposed-decision" #ed (change)="setDecision(ed.value)">
              <option value="open" [selected]="decision() === 'open'">Without not affected and false positives</option>
              <option value="dismissed" [selected]="decision() === 'dismissed'">Only not affected and false positives</option>
              <option value="all" [selected]="decision() === 'all'">All</option>
            </select>
          </form>
          @if (decision() === 'open' && dismissed(d.dismissed); as text) {
            <p class="muted" id="dismissed-items">{{ text }}</p>
          }
          @if (exposedError(); as message) {
            <p appMessage kind="error" role="alert">{{ message }}</p>
          } @else if (items().length === 0) {
            <p class="muted">No item you may read has this vulnerability.</p>
          } @else {
            <div appTableScroll label="Exposed items">
              <table appTable id="exposed-items">
                <caption class="visually-hidden">Items that have {{ d.code }}, highest business reach first</caption>
                <thead>
                  <tr>
                    @if (anyDecidable()) {
                      <th scope="col" class="c-cve__choose"><span class="visually-hidden">Choose</span></th>
                    }
                    <th scope="col">Item</th>
                    <th scope="col">Class</th>
                    <th scope="col">Organization</th>
                    <th scope="col">Owner</th>
                    <th scope="col">Versions</th>
                    <th scope="col">Reaches</th>
                    <th scope="col">Since</th>
                    @if (anyDecision()) {
                      <th scope="col">Decision</th>
                    }
                  </tr>
                </thead>
                <tbody>
                  @for (e of items(); track e.id) {
                    <tr>
                      @if (anyDecidable()) {
                        <td class="c-cve__choose">
                          @if (e.may_decide) {
                            <input
                              type="checkbox"
                              [attr.aria-label]="'Choose ' + e.ci.name"
                              [checked]="chosen().has(e.ci.id)"
                              (change)="choose(e.ci.id, $any($event.target).checked)"
                            />
                          }
                        </td>
                      }
                      <th scope="row"><a [routerLink]="['/cis', e.ci.id]" [queryParams]="{ tab: 'security' }">{{ e.ci.name }}</a></th>
                      <td>{{ e.ci.class_label }}</td>
                      <td class="c-cve__wrap">{{ e.ci.organization_name ?? '—' }}</td>
                      <td class="c-cve__wrap">{{ contact(e) }}</td>
                      <td class="c-cve__versions">
                        @for (line of versions(e); track $index) {
                          <div>{{ line }}</div>
                        }
                      </td>
                      <td class="c-cve__wrap">{{ reachOf(e) }}</td>
                      <td>{{ e.opened_at | date: 'yyyy-MM-dd' : 'UTC' }}</td>
                      @if (anyDecision()) {
                        <td>
                          {{ decisionOf(e) }}
                          @if (e.decision) {
                            <br /><span class="muted">by {{ e.decision.decided_by }}</span>
                          }
                        </td>
                      }
                    </tr>
                  }
                </tbody>
              </table>
            </div>
            @if (items().length < exposedTotal()) {
              <p class="c-cve__more">
                <button type="button" [disabled]="busy()" (click)="more()">Show more items</button>
                <span class="muted">{{ items().length }} of {{ exposedTotal() }}</span>
              </p>
            }
            @if (chosen().size > 0) {
              <app-decision-form
                prefix="cve-decide"
                [code]="d.code"
                [ciIds]="chosenIds()"
                (decided)="onDecided($event)"
                (cancelled)="chosen.set(emptySet())"
              />
            }
          }
          @if (decidedText(); as message) {
            <p appMessage kind="success" role="status">{{ message }}</p>
          }
        </section>

        <section appSection id="decisions">
          <h2>Decisions</h2>
          <app-decision-history [code]="d.code" [version]="historyVersion()" (revoked)="reload()" />
        </section>

        <section appSection id="fix">
          <h2>What to do</h2>
          @if (fixes().length === 0) {
            <p class="muted" id="fixed-versions-none">No exposed item listed, so there is no version to fix.</p>
          } @else {
            <ul id="fixed-versions" class="c-cve__fixes">
              @for (f of fixes(); track f.package) {
                <li>{{ fixText(f) }}</li>
              }
            </ul>
            <p class="muted">From the {{ items().length === 1 ? 'exposed item' : items().length + ' exposed items' }} listed above.</p>
          }
        </section>

        <section appSection id="patches">
          <app-cve-patches [code]="d.code" [filter]="filter()" />
        </section>

        <details class="c-cve__fold" id="feeds-fold">
          <summary>What the feeds say</summary>
          <section appSection id="feeds">
            <h2 class="visually-hidden">What the feeds say</h2>
            @if (d.statements.length === 0) {
              <p class="muted">No feed names a package for it.</p>
            } @else {
              <div appTableScroll label="What the feeds say">
                <table appTable id="feed-statements">
                  <caption class="visually-hidden">What each feed says this vulnerability affects</caption>
                  <thead>
                    <tr>
                      <th scope="col">Feed</th>
                      <th scope="col">Package</th>
                      <th scope="col">Versions</th>
                      <th scope="col">Data of</th>
                    </tr>
                  </thead>
                  <tbody>
                    @for (s of d.statements; track $index) {
                      <tr>
                        <td>{{ s.feed_label ?? s.feed }}<br /><span class="muted u-mono">{{ s.doc_key }}</span></td>
                        <td class="is-wrap">{{ statementPackage(s) }}</td>
                        <td class="is-wrap">{{ statementVersions(s) }}</td>
                        <td>{{ s.data_date ? s.data_date.slice(0, 10) : 'Not known' }}</td>
                      </tr>
                    }
                  </tbody>
                </table>
              </div>
            }
            <p class="muted">{{ feeds(d.feeds) }}.</p>
          </section>
        </details>
        @if (d.links.length > 0) {
          <details class="c-cve__fold" id="references-fold">
            <summary>References</summary>
            <section appSection id="references">
              <h2 class="visually-hidden">References</h2>
              <ul>
                @for (l of d.links; track $index) {
                  <li><a [href]="l.url" rel="noopener noreferrer" target="_blank">{{ l.url }}</a></li>
                }
              </ul>
            </section>
          </details>
        }
      </div>
    } @else {
      <header appPageHeader [heading]="code()"></header>
      <p appLoading>Loading…</p>
    }
  `,
})
export class CveDetail {
  private readonly api = inject(VulnerabilitiesApi);
  /** The organization scope of the top bar (UX plan step U18): the counts and the items follow it. */
  private readonly orgScope = inject(OrgScope);
  private readonly route = inject(ActivatedRoute);
  private readonly title = inject(Title);

  protected readonly code = signal('');
  protected readonly filter = signal<OrganizationFilter>({});
  protected readonly detail = signal<VulnerabilityDetail | null>(null);
  protected readonly freshness = signal<string | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly items = signal<ExposedItem[]>([]);
  protected readonly exposedTotal = signal(0);
  protected readonly exposedError = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly decision = signal<DecisionFilter>('open');
  /** The items chosen for a decision. */
  protected readonly chosen = signal<ReadonlySet<string>>(new Set());
  protected readonly chosenIds = computed(() => [...this.chosen()]);
  protected readonly anyDecidable = computed(() => this.items().some((e) => e.may_decide));
  /** The column of decisions is shown when an item listed has one. */
  protected readonly anyDecision = computed(() => this.items().some((e) => e.decision));
  protected readonly decidedText = signal<string | null>(null);
  protected readonly historyVersion = signal(0);
  protected readonly decisionOf = exposedDecision;
  protected readonly dismissed = dismissedText;
  protected readonly backParams = computed(() => {
    const f = this.filter();
    return f.organization ? { organization: f.organization, sub: f.subOrganizations === false ? 'no' : null } : {};
  });
  protected readonly word = levelWord;
  protected readonly score = scoreText;
  protected readonly epss = epssPercent;
  protected readonly feeds = feedDates;
  protected readonly contact = contactText;
  protected readonly versions = exposedVersions;
  protected readonly statementPackage = statementPackage;
  protected readonly statementVersions = statementVersions;
  /** "What to do": the fixed versions of the packages of the exposed items listed. */
  protected readonly fixes = computed(() => fixLines(this.items()));
  protected readonly fixText = fixText;
  protected readonly exportError = signal<string | null>(null);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  /** The folded parts this page opened for paper; they close again after the print. */
  private openedForPrint: HTMLDetailsElement[] = [];
  private latest = 0;

  constructor() {
    // Paper shows the folded parts open: the print media (a print preview, a test) and the print events.
    if (typeof matchMedia === 'function') {
      const query = matchMedia('print');
      const change = (e: MediaQueryListEvent) => (e.matches ? this.openFolds() : this.closeFolds());
      const before = () => this.openFolds();
      const after = () => {
        if (!query.matches) this.closeFolds();
      };
      query.addEventListener('change', change);
      window.addEventListener('beforeprint', before);
      window.addEventListener('afterprint', after);
      inject(DestroyRef).onDestroy(() => {
        query.removeEventListener('change', change);
        window.removeEventListener('beforeprint', before);
        window.removeEventListener('afterprint', after);
      });
    }
    this.route.paramMap.pipe(takeUntilDestroyed()).subscribe((params) => {
      this.code.set(params.get('code') ?? '');
      this.filter.set(filterOf(this.route.snapshot.queryParamMap, this.orgScope.ids()));
      void this.load();
    });
    this.route.queryParamMap.pipe(takeUntilDestroyed()).subscribe((params) => {
      const next = filterOf(params, this.orgScope.ids());
      if (filterKey(next) !== filterKey(this.filter())) {
        this.filter.set(next);
        void this.load();
      }
    });
  }

  protected why(d: VulnerabilityDetail): string {
    return [
      d.kev_added ? 'Known exploited.' : '',
      reachText(d.reach_criticality, d.services[0]?.criticality ?? null),
      itemsText(d.exposed_items, d.to_check, d.accepted),
    ]
      .filter((s) => s)
      .join(' ');
  }

  /** The owners of the exposed items listed, each once, in the order of the list (highest reach first). */
  protected readonly owners = computed(() => [...new Set(this.items().map(contactText).filter((o) => o))]);

  /** Prints with the folded parts open; they close again after. */
  protected print(): void {
    this.openFolds();
    window.print();
    if (typeof matchMedia !== 'function' || !matchMedia('print').matches) this.closeFolds();
  }

  /** Opens the folded parts that are closed, for paper. */
  private openFolds(): void {
    for (const d of this.host.nativeElement.querySelectorAll<HTMLDetailsElement>('details.c-cve__fold:not([open])')) {
      d.open = true;
      this.openedForPrint.push(d);
    }
  }

  private closeFolds(): void {
    for (const d of this.openedForPrint) d.open = false;
    this.openedForPrint = [];
  }

  /** Every exposed item the person may read (with the filter of the decisions shown), page by page. */
  private async allExposed(): Promise<ExposedItem[]> {
    const all: ExposedItem[] = [];
    for (;;) {
      const next = await this.api.exposed(this.code(), this.filter(), EXPORT_PAGE, all.length, this.decision());
      all.push(...next.items);
      if (next.items.length === 0 || all.length >= next.total) return all;
    }
  }

  protected exportExposed(): Promise<void> {
    return this.export('exposed');
  }

  protected exportOwners(): Promise<void> {
    return this.export('owners');
  }

  private async export(what: 'exposed' | 'owners'): Promise<void> {
    this.exportError.set(null);
    const code = this.detail()?.code ?? this.code();
    try {
      const items = await this.allExposed();
      const text = what === 'exposed' ? exposedCsv(code, items) : ownersCsv(code, items);
      saveFile(new Blob([text], { type: 'text/csv;charset=utf-8' }), exportFileName(what, code));
    } catch (e) {
      this.exportError.set(errorText(e instanceof ApiError ? e.status : null, 'The exposed items'));
    }
  }

  protected reachOf(e: ExposedItem): string {
    return reachWord(e);
  }

  protected emptySet(): ReadonlySet<string> {
    return new Set();
  }

  protected choose(id: string, on: boolean): void {
    const next = new Set(this.chosen());
    if (on) {
      next.add(id);
    } else {
      next.delete(id);
    }
    this.chosen.set(next);
  }

  protected setDecision(value: string): void {
    this.decision.set(value === 'dismissed' || value === 'all' ? value : 'open');
    this.decidedText.set(null);
    void this.load(true);
  }

  protected onDecided(made: Decision[]): void {
    const n = made.length;
    this.decidedText.set(`The decision was recorded for ${n} item${n === 1 ? '' : 's'}.`);
    void this.reload();
  }

  /** After a decision or a revocation: the page again, keeping the message. */
  protected async reload(): Promise<void> {
    this.historyVersion.update((v) => v + 1);
    await this.load(true);
  }

  private async load(keepMessage = false): Promise<void> {
    const code = this.code();
    const filter = this.filter();
    const ticket = ++this.latest;
    if (!keepMessage) {
      this.detail.set(null);
      this.decidedText.set(null);
    }
    this.error.set(null);
    this.freshness.set(null);
    this.items.set([]);
    this.chosen.set(new Set());
    this.exposedError.set(null);
    if (!code) return;
    try {
      // The detail first: its 404 carries the feed times. Its own failure must not be hidden by the other call's.
      const exposedCall = this.api.exposed(code, filter, PAGE_SIZE, 0, this.decision());
      exposedCall.catch(() => undefined);
      const detail = await this.api.detail(code, filter);
      const exposed = await exposedCall;
      if (ticket !== this.latest) return;
      this.title.setTitle(`${detail.code} · Vulnerabilities · Cairn`);
      this.detail.set(detail);
      this.items.set(exposed.items);
      this.exposedTotal.set(exposed.total);
      // Loaded while on paper (a print preview): the folded parts, once drawn, open.
      if (typeof matchMedia === 'function' && matchMedia('print').matches) whenDrawn(() => this.openFolds());
    } catch (e) {
      if (ticket !== this.latest) return;
      const status = e instanceof ApiError ? e.status : null;
      this.error.set(status === 404 ? 'No feed Cairn reads knows this vulnerability.' : errorText(status, 'This vulnerability'));
      if (status === 404 && e instanceof ApiError) this.freshness.set(freshnessText(e.body));
    }
  }

  protected async more(): Promise<void> {
    const ticket = this.latest;
    this.busy.set(true);
    try {
      const next = await this.api.exposed(this.code(), this.filter(), PAGE_SIZE, this.items().length, this.decision());
      if (ticket !== this.latest) return;
      this.items.update((list) => [...list, ...next.items]);
    } catch (e) {
      if (ticket !== this.latest) return;
      this.exposedError.set(errorText(e instanceof ApiError ? e.status : null, 'The exposed items'));
    } finally {
      this.busy.set(false);
    }
  }
}
