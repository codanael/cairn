import { formatDate } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Feed, RankedVulnerability, Trend, VulnerabilityDetail } from './api';
import { ApiError } from './api.service';
import { FeedsApi } from './feeds-api';
import { errorText } from './format';
import { countText } from './quality-rule';
import { Banner } from './ui/banner';
import { Chart } from './ui/chart';
import { Empty } from './ui/empty';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { Crit } from './ui/status';
import { Table, TableScroll } from './ui/table';
import { VulnTrend } from './vuln-trend';
import { VulnerabilitiesApi } from './vulnerabilities-api';

// The Security blocks of Home (UX plan step U6, section 5.1): the line of the feeds (a Banner when a feed is late or
// its last import failed), the counts of the Vulnerabilities page as tiles, the business services at risk and the
// open exposures over time. Existing APIs only: `GET /feeds`, `GET /vulnerabilities`, `GET /vulnerabilities/detail`
// and `GET /vulnerabilities/trend`. Each block is its own request; a block that fails shows its own error.

function failure(e: unknown, what: string): string {
  return errorText(e instanceof ApiError ? e.status : null, what);
}

const MORE_STYLE = `.c-home-more { margin: var(--space-3) 0 0; }`;

/** "2026-12-10 06:00 UTC". */
export function utcText(iso: string): string {
  return `${formatDate(iso, 'yyyy-MM-dd HH:mm', 'en-US', 'UTC')} UTC`;
}

/** A feed that is on and needs someone: no successful import for 48 hours (the daily check), or its last import failed. */
export interface FeedProblem {
  code: string;
  label: string;
  why: string;
}

/** The feeds that are on and late or in error, with why, in words. A feed that is off is never late. */
export function feedProblems(feeds: readonly Feed[]): FeedProblem[] {
  const out: FeedProblem[] = [];
  for (const f of feeds) {
    if (!f.enabled) continue;
    if (f.stale_since) {
      out.push({ code: f.code, label: f.label, why: f.last_success_at ? 'no successful import for 48 hours' : 'never imported' });
    } else if (f.last_import?.state === 'failed') {
      out.push({ code: f.code, label: f.label, why: 'the last import failed' });
    }
  }
  return out;
}

/** "Vulnerability data: OSV Maven of 2026-12-10 06:00 UTC; CISA KEV: no data yet." The feeds that are on only. */
export function feedLine(feeds: readonly Feed[]): string {
  const on = feeds.filter((f) => f.enabled);
  const parts = on.map((f) => (f.data_date ? `${f.label} of ${utcText(f.data_date)}` : `${f.label}: no data yet`));
  return `Vulnerability data: ${parts.join('; ')}.`;
}

/** "CISA KEV: no successful import for 48 hours; OSV Maven: the last import failed." */
export function problemsText(problems: readonly FeedProblem[]): string {
  return `${problems.map((p) => `${p.label}: ${p.why}`).join('; ')}.`;
}

/**
 * The line of the feeds: the date of the data of each feed that is on. When one is late or its last import failed it
 * turns into a warning Banner that names it, with the link to the Feeds page. No feed on: the next step.
 */
@Component({
  selector: 'app-home-feeds',
  imports: [RouterLink, Banner, Empty, Message],
  changeDetection: ChangeDetectionStrategy.OnPush,
  styles: `.c-home-feeds { margin: 0 0 var(--space-4); color: var(--text-muted); }`,
  template: `
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (feeds(); as list) {
      @if (on() === 0) {
        <div appEmpty>
          <p class="c-empty__text">No vulnerability feed is on, so Cairn finds no vulnerability. Ask a Cairn administrator to turn a feed on.</p>
          <a routerLink="/feeds">Open the feeds</a>
        </div>
      } @else if (problems().length > 0) {
        <div appBanner kind="warning" id="home-feeds-late">
          <strong>The vulnerability data may be out of date.</strong> {{ problemText() }} The counts below can miss new vulnerabilities.
          <a bannerAction routerLink="/feeds">Open the feeds</a>
        </div>
        <p class="c-home-feeds" id="home-feeds-line">{{ line() }}</p>
      } @else {
        <p class="c-home-feeds" id="home-feeds-line">{{ line() }}</p>
      }
    }
  `,
})
export class HomeFeeds {
  private readonly api = inject(FeedsApi);
  protected readonly feeds = signal<Feed[] | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly on = computed(() => (this.feeds() ?? []).filter((f) => f.enabled).length);
  protected readonly problems = computed(() => feedProblems(this.feeds() ?? []));
  protected readonly problemText = computed(() => problemsText(this.problems()));
  protected readonly line = computed(() => feedLine(this.feeds() ?? []));

  constructor() {
    this.api.feeds().then(
      (list) => this.feeds.set(list),
      (e: unknown) => this.error.set(failure(e, 'The state of the feeds')),
    );
  }
}

/** A tile: its label, its number and the filter of the Vulnerabilities page that gives the same number. */
export interface ExposureTile {
  id: string;
  label: string;
  value: number;
  params: Record<string, string>;
}

/** The counts of the Vulnerabilities page, each with the filter that shows it there. */
export interface ExposureCounts {
  open: number;
  items: number;
  kev: number;
  critical: number;
}

/** The tiles, in their order; each number is the one the Vulnerabilities page shows with the same filter. */
export function exposureTiles(c: ExposureCounts): ExposureTile[] {
  return [
    { id: 'open', label: 'Open vulnerabilities', value: c.open, params: {} },
    { id: 'items', label: 'Items with an open vulnerability', value: c.items, params: {} },
    { id: 'kev', label: 'Known exploited', value: c.kev, params: { kev: 'yes' } },
    { id: 'critical', label: 'Reach a critical item or service', value: c.critical, params: { criticality: 'critical' } },
  ];
}

/**
 * The tiles: the counts of the Vulnerabilities page (its default filters: every organization the person may read,
 * without the exposures decided not affected or false positive), each a link to that page with the same filter.
 */
@Component({
  selector: 'app-home-exposure',
  imports: [RouterLink, Chart, Empty, Loading, Message],
  changeDetection: ChangeDetectionStrategy.OnPush,
  styles: MORE_STYLE,
  template: `
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (tiles(); as list) {
      @if (list[0].value === 0) {
        <div appEmpty>
          <p class="c-empty__text">No open vulnerability on the items you may read. Cairn checks the items again after each import of the feeds.</p>
          <a routerLink="/vulnerabilities">Open the vulnerabilities</a>
        </div>
      } @else {
        <div appChart>
          <div class="c-tiles" id="home-tiles">
            @for (t of list; track t.id) {
              <div class="c-tile" [attr.data-tile]="t.id">
                <p class="c-tile__label" [id]="'home-tile-' + t.id">{{ t.label }}</p>
                <p class="number c-tile__value">
                  <a [routerLink]="['/vulnerabilities']" [queryParams]="t.params" [attr.aria-describedby]="'home-tile-' + t.id">{{ count(t.value) }}</a>
                </p>
              </div>
            }
          </div>
        </div>
        <p class="c-home-more"><a routerLink="/vulnerabilities">All vulnerabilities</a></p>
      }
    } @else {
      <p appLoading>Loading the counts…</p>
    }
  `,
})
export class HomeExposure {
  private readonly api = inject(VulnerabilitiesApi);
  protected readonly tiles = signal<ExposureTile[] | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly count = countText;

  constructor() {
    void this.load();
  }

  private async load(): Promise<void> {
    try {
      // The same queries as the page with each filter; one row is enough, the counts do not depend on the page.
      const [all, kev, critical] = await Promise.all([
        this.api.ranked({ limit: 1 }),
        this.api.ranked({ kev: true, limit: 1 }),
        this.api.ranked({ criticality: 'critical', limit: 1 }),
      ]);
      this.tiles.set(exposureTiles({ open: all.total, items: all.items_exposed, kev: kev.total, critical: critical.total }));
    } catch (e) {
      this.error.set(failure(e, 'The counts of the vulnerabilities'));
    }
  }
}

/** The vulnerabilities read for "Business services at risk": the most urgent that reach a business service. */
export const SERVICE_CVES = 5;
/** The rows of "Business services at risk". */
export const SERVICE_ROWS = 10;
/** The page of the ranked list the block looks in for the vulnerabilities that reach a business service. */
export const RANKED_LOOK = 50;

const RANK: Readonly<Record<string, number>> = { critical: 4, high: 3, medium: 2, low: 1 };

/** A business service at risk: the most urgent vulnerability that reaches it, and how many of those read reach it. */
export interface ServiceRow {
  id: string;
  name: string;
  criticality: string | null;
  organization: string | null;
  worst: string;
  kev: boolean;
  vulnerabilities: number;
}

/** The vulnerabilities of the ranked page to read: the first ones that reach a business service, in the ranked order. */
export function reachingServices(items: readonly RankedVulnerability[], n = SERVICE_CVES): RankedVulnerability[] {
  return items.filter((v) => v.service_criticality !== null).slice(0, n);
}

/**
 * The business services of these vulnerabilities (given in the ranked order, most urgent first): each once, with the
 * first vulnerability that reaches it (the most urgent) and the number that reach it. The most critical first, then
 * in the order of the most urgent vulnerability.
 */
export function servicesAtRisk(details: readonly Pick<VulnerabilityDetail, 'code' | 'kev_added' | 'services'>[]): ServiceRow[] {
  const rows = new Map<string, ServiceRow>();
  for (const d of details) {
    for (const s of d.services) {
      const row = rows.get(s.id);
      if (row) {
        row.vulnerabilities++;
      } else {
        rows.set(s.id, {
          id: s.id,
          name: s.name,
          criticality: s.criticality,
          organization: s.organization_name,
          worst: d.code,
          kev: d.kev_added !== null,
          vulnerabilities: 1,
        });
      }
    }
  }
  const order = [...rows.values()];
  return order
    .map((row, i) => ({ row, i }))
    .sort((a, b) => (RANK[b.row.criticality ?? ''] ?? 0) - (RANK[a.row.criticality ?? ''] ?? 0) || a.i - b.i)
    .map((x) => x.row);
}

/**
 * "Business services at risk": the business services that the most urgent vulnerabilities reach (what the failure of
 * their exposed items impacts), from the page of each vulnerability. Each row links to the service and to its most
 * urgent vulnerability.
 */
@Component({
  selector: 'app-home-services',
  imports: [RouterLink, Crit, Empty, Loading, Message, Table, TableScroll],
  changeDetection: ChangeDetectionStrategy.OnPush,
  styles: MORE_STYLE,
  template: `
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (rows(); as list) {
      @if (list.length === 0) {
        <div appEmpty>
          <p class="c-empty__text">{{ emptyText() }}</p>
          <a routerLink="/vulnerabilities">Open the vulnerabilities</a>
        </div>
      } @else {
        <div appTableScroll label="Business services at risk">
          <table appTable id="home-services">
            <caption class="visually-hidden">Business services that the most urgent vulnerabilities put at risk, the most critical first</caption>
            <thead>
              <tr>
                <th scope="col">Business service</th>
                <th scope="col">Organization</th>
                <th scope="col">Criticality</th>
                <th scope="col">Most urgent vulnerability</th>
                <th scope="col" class="is-num">Vulnerabilities</th>
              </tr>
            </thead>
            <tbody>
              @for (s of shown(); track s.id) {
                <tr>
                  <th scope="row"><a [routerLink]="['/cis', s.id]">{{ s.name }}</a></th>
                  <td>{{ s.organization ?? '—' }}</td>
                  <td><span [appCrit]="s.criticality"></span></td>
                  <td>
                    <a class="u-mono" [routerLink]="['/vulnerabilities', s.worst]">{{ s.worst }}</a>
                    @if (s.kev) {
                      known exploited
                    }
                  </td>
                  <td class="is-num">{{ s.vulnerabilities }}</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
        <p class="muted" id="home-services-note">{{ note() }}</p>
        <p class="c-home-more"><a routerLink="/vulnerabilities">All vulnerabilities</a></p>
      }
    } @else {
      <p appLoading>Loading the business services at risk…</p>
    }
  `,
})
export class HomeServices {
  private readonly api = inject(VulnerabilitiesApi);
  protected readonly rows = signal<ServiceRow[] | null>(null);
  protected readonly read = signal(0);
  /** The ranked page looked in, and whether more vulnerabilities are open than it holds. */
  protected readonly looked = signal(0);
  protected readonly more = signal(false);
  /** With more open vulnerabilities than the page looked in, "none" holds only for that page: say so. */
  protected readonly emptyText = computed(() =>
    this.more()
      ? `None of the ${this.looked()} most urgent vulnerabilities reaches a business service you may read. Others may: look in the list.`
      : 'No business service you may read depends on an item with an open vulnerability.',
  );
  protected readonly error = signal<string | null>(null);
  protected readonly shown = computed(() => (this.rows() ?? []).slice(0, SERVICE_ROWS));
  protected readonly note = computed(() => {
    const total = this.rows()?.length ?? 0;
    const n = this.read();
    const from = n === 1 ? 'From the most urgent vulnerability that reaches a business service.' : `From the ${n} most urgent vulnerabilities that reach a business service.`;
    return total > SERVICE_ROWS ? `${from} ${SERVICE_ROWS} of ${total} services, the most critical first.` : from;
  });

  constructor() {
    void this.load();
  }

  private async load(): Promise<void> {
    try {
      const page = await this.api.ranked({ limit: RANKED_LOOK });
      const cves = reachingServices(page.items);
      const details = await Promise.all(cves.map((v) => this.api.detail(v.code)));
      this.read.set(cves.length);
      this.looked.set(page.items.length);
      this.more.set(page.total > page.items.length);
      this.rows.set(servicesAtRisk(details));
    } catch (e) {
      this.error.set(failure(e, 'The business services at risk'));
    }
  }
}

/** "Open exposures over time": the line of the last 90 days, the chart of the Vulnerabilities page. */
@Component({
  selector: 'app-home-trend',
  imports: [RouterLink, Loading, Message, VulnTrend],
  changeDetection: ChangeDetectionStrategy.OnPush,
  styles: MORE_STYLE,
  template: `
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (trend(); as t) {
      <p class="muted">Pairs of item and vulnerability open at the end of each day (UTC), in the last 90 days. Not affected and false positives are not counted.</p>
      <app-vuln-trend [days]="t.days" />
      <p class="c-home-more"><a routerLink="/vulnerabilities" fragment="trend">The open exposures on the Vulnerabilities page</a></p>
    } @else {
      <p appLoading>Loading the open exposures over time…</p>
    }
  `,
})
export class HomeTrend {
  private readonly api = inject(VulnerabilitiesApi);
  protected readonly trend = signal<Trend | null>(null);
  protected readonly error = signal<string | null>(null);

  constructor() {
    this.api.trend({}, 90).then(
      (t) => this.trend.set(t),
      (e: unknown) => this.error.set(failure(e, 'The open exposures over time')),
    );
  }
}
