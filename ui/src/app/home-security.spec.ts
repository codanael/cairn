import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { DashboardList, Feed, Me, RankedVulnerability, SavedQueryList, Trend, VulnerabilityDetail, VulnerabilityPage } from './api';
import { ApiError } from './api.service';
import { Auth, WRITER_ROLES } from './auth';
import { DashboardsApi } from './dashboards-api';
import { FeedsApi } from './feeds-api';
import { HomeApi } from './home-api';
import { HOME_BLOCKS, SECURITY_BLOCKS, homeBlocks } from './home-blocks';
import { exposureTiles, feedLine, feedProblems, problemsText, reachingServices, servicesAtRisk } from './home-security';
import { SavedQueriesApi } from './saved-queries-api';
import { SearchApi } from './search-api';
import { FakeApi, providers, settled } from './testing';
import { RankedQuery, VulnerabilitiesApi } from './vulnerabilities-api';

// UX plan step U6: the Security blocks of Home. The line of the feeds and its Banner, the tiles with the counts of the
// Vulnerabilities page, the business services at risk, the trend, print, and their empty states and errors.

function fakeAuth(roles: string[]) {
  const user = signal<Me | null>({ auth_mode: 'oidc', subject: 's-1', preferred_username: 'ros', name: 'Ros Example', roles });
  return {
    mode: signal<'open' | 'oidc'>('oidc'),
    status: signal('ready'),
    user,
    error: signal<string | null>(null),
    canWrite: computed(() => roles.some((r) => WRITER_ROLES.includes(r))),
    displayName: computed(() => user()?.name ?? ''),
    signOut: vi.fn(),
    signInAgain: vi.fn(),
  };
}

function feed(code: string, label: string, extra: Partial<Feed> = {}): Feed {
  return {
    code,
    label,
    kind: code === 'kev' ? 'kev' : 'osv',
    path: code,
    enabled: true,
    last_success_at: '2026-12-10T06:20:05Z',
    data_date: '2026-12-10T06:00:00Z',
    stale_since: null,
    documents: 10,
    updated_by: null,
    updated_at: '2026-12-01T00:00:00Z',
    last_import: null,
    ...extra,
  };
}

function ranked(code: string, extra: Partial<RankedVulnerability> = {}): RankedVulnerability {
  return {
    code,
    summary: null,
    severity: 'critical',
    cvss_score: 9.8,
    published: null,
    withdrawn: false,
    kev_added: null,
    kev_due: null,
    kev_ransomware: null,
    epss_score: null,
    epss_percentile: null,
    items: 1,
    to_check: 0,
    accepted: 0,
    reach_criticality: 'critical',
    service_criticality: 'critical',
    ...extra,
  };
}

function service(id: string, name: string, criticality: 'critical' | 'high' | 'medium' | 'low' | null) {
  return { id, name, criticality, depth: 1, organization_id: 'o-1', organization_name: 'Retail Banking' };
}

type Detail = Pick<VulnerabilityDetail, 'code' | 'kev_added' | 'services'>;

class FakeVulns implements Partial<VulnerabilitiesApi> {
  total = 12;
  itemsExposed = 7;
  kev = 3;
  critical = 5;
  items: RankedVulnerability[] = [
    ranked('CVE-2021-44228', { kev_added: '2021-12-10' }),
    ranked('CVE-2024-0001', { service_criticality: null }),
    ranked('CVE-2023-44487', { service_criticality: 'high' }),
  ];
  details: Record<string, Detail> = {
    'CVE-2021-44228': { code: 'CVE-2021-44228', kev_added: '2021-12-10', services: [service('s-pay', 'Payments', 'critical')] },
    'CVE-2023-44487': {
      code: 'CVE-2023-44487',
      kev_added: null,
      services: [service('s-trade', 'Trade reporting', 'high'), service('s-pay', 'Payments', 'critical')],
    },
  };
  trendDays: Trend['days'] = [];
  fail: 'ranked' | 'trend' | null = null;
  asked: RankedQuery[] = [];
  detailsAsked: string[] = [];

  ranked(query: RankedQuery = {}): Promise<VulnerabilityPage> {
    this.asked.push(query);
    if (this.fail === 'ranked') return Promise.reject(new ApiError(500, 'x'));
    const total = query.kev ? this.kev : query.criticality ? this.critical : this.total;
    const items = this.items.slice(0, query.limit ?? 50);
    return Promise.resolve({ total, items_exposed: this.itemsExposed, limit: query.limit ?? 50, offset: 0, decision: 'open', reach_computed_at: null, feeds: [], items });
  }
  detail(code: string): Promise<VulnerabilityDetail> {
    this.detailsAsked.push(code);
    return Promise.resolve(this.details[code] as VulnerabilityDetail);
  }
  trend(): Promise<Trend> {
    if (this.fail === 'trend') return Promise.reject(new ApiError(503, 'x'));
    return Promise.resolve({ days: this.trendDays, first_day: null, last_day: null });
  }
}

class FakeFeeds implements Partial<FeedsApi> {
  list: Feed[] | ApiError = [feed('osv-maven', 'OSV, Maven'), feed('kev', 'CISA KEV')];
  feeds(): Promise<Feed[]> {
    return this.list instanceof ApiError ? Promise.reject(this.list) : Promise.resolve(this.list);
  }
}

const EMPTY = { total: 0, limit: 10, offset: 0, items: [] };

async function openHome(roles: string[], vulns = new FakeVulns(), feeds = new FakeFeeds()) {
  TestBed.configureTestingModule({
    providers: [
      ...providers(new FakeApi()),
      { provide: Auth, useValue: fakeAuth(roles) },
      { provide: HomeApi, useValue: { myPerson: () => Promise.resolve(null) } },
      { provide: DashboardsApi, useValue: { favourites: () => Promise.resolve(EMPTY as DashboardList), get: () => Promise.reject(new ApiError(404, 'x')) } },
      { provide: SavedQueriesApi, useValue: { list: () => Promise.resolve(EMPTY as SavedQueryList) } },
      { provide: SearchApi, useValue: {} },
      { provide: VulnerabilitiesApi, useValue: vulns },
      { provide: FeedsApi, useValue: feeds },
    ],
  });
  const harness = await RouterTestingHarness.create('/home');
  for (let i = 0; i < 3; i++) {
    await settled(harness.fixture);
    await new Promise((done) => setTimeout(done));
  }
  await settled(harness.fixture);
  return harness.routeNativeElement as HTMLElement;
}

function text(el: Element | null): string {
  return (el?.textContent ?? '').replace(/\s+/g, ' ').trim();
}

function headings(el: HTMLElement): string[] {
  return Array.from(el.querySelectorAll('h2')).map((h) => text(h));
}

describe('the Security blocks of Home: logic', () => {
  it('puts the Security blocks first for security only', () => {
    expect(HOME_BLOCKS.security.slice(0, 4)).toEqual([...SECURITY_BLOCKS]);
    for (const profile of ['editor', 'reader', 'data-care', 'administrator', 'everything'] as const) {
      expect(HOME_BLOCKS[profile].some((b) => SECURITY_BLOCKS.includes(b)), profile).toBe(false);
    }
    expect(homeBlocks(['editor', 'security'])).toEqual(['attention', 'changes', 'mine', 'searches', 'dashboards', ...SECURITY_BLOCKS]);
  });

  it('finds the feeds that are late or in error, never one that is off', () => {
    const feeds = [
      feed('a', 'A'),
      feed('b', 'B', { stale_since: '2026-12-11T00:00:00Z' }),
      feed('c', 'C', { stale_since: '2026-12-11T00:00:00Z', last_success_at: null }),
      feed('d', 'D', { last_import: { state: 'failed' } as Feed['last_import'] }),
      feed('e', 'E', { enabled: false, stale_since: '2026-12-11T00:00:00Z' }),
    ];
    const problems = feedProblems(feeds);
    expect(problems.map((p) => p.code)).toEqual(['b', 'c', 'd']);
    expect(problemsText(problems)).toBe('B: no successful import for 48 hours; C: never imported; D: the last import failed.');
  });

  it('writes the line of the feeds in UTC, for the feeds that are on', () => {
    const line = feedLine([
      feed('a', 'OSV, Maven', { data_date: '2026-12-10T08:00:00+02:00' }),
      feed('b', 'CISA KEV', { data_date: null }),
      feed('c', 'Off', { enabled: false }),
    ]);
    expect(line).toBe('Vulnerability data: OSV, Maven of 2026-12-10 06:00 UTC; CISA KEV: no data yet.');
  });

  it('gives each tile the filter of the Vulnerabilities page that counts the same', () => {
    const tiles = exposureTiles({ open: 12, items: 7, kev: 3, critical: 5 });
    expect(tiles.map((t) => [t.label, t.value, t.params])).toEqual([
      ['Open vulnerabilities', 12, {}],
      ['Items with an open vulnerability', 7, {}],
      ['Known exploited', 3, { kev: 'yes' }],
      ['Reach a critical item or service', 5, { criticality: 'critical' }],
    ]);
  });

  it('lists each service once, the most critical first, with its most urgent vulnerability', () => {
    const vulns = new FakeVulns();
    expect(reachingServices(vulns.items).map((v) => v.code)).toEqual(['CVE-2021-44228', 'CVE-2023-44487']);
    expect(reachingServices(vulns.items, 1).map((v) => v.code)).toEqual(['CVE-2021-44228']);
    const rows = servicesAtRisk([vulns.details['CVE-2023-44487'], vulns.details['CVE-2021-44228']]);
    expect(rows.map((r) => [r.name, r.worst, r.vulnerabilities, r.kev])).toEqual([
      ['Payments', 'CVE-2023-44487', 2, false],
      ['Trade reporting', 'CVE-2023-44487', 1, false],
    ]);
  });
});

describe('the Security blocks of Home: the page', () => {
  it('gives the rssi and the risk manager the Security blocks first, and Print', async () => {
    for (const role of ['rssi', 'risk-manager']) {
      TestBed.resetTestingModule();
      const el = await openHome([role]);
      expect(headings(el)).toEqual(['Vulnerabilities', 'Business services at risk', 'Open exposures over time', 'Starred dashboards', 'My items', 'Starred searches']);
      expect(text(el.querySelector('#print-home'))).toBe('Print');
      expect(el.querySelector('p.c-print-line')).not.toBeNull();
    }
  });

  it('gives no Security block and no Print to another profile', async () => {
    const el = await openHome(['it-manager']);
    expect(el.querySelector('#home-feeds, #home-tiles, #home-services, #print-home')).toBeNull();
  });

  it('shows the counts of the Vulnerabilities page, each a link to it with the same filter', async () => {
    const vulns = new FakeVulns();
    const el = await openHome(['rssi'], vulns);
    const tiles = Array.from(el.querySelectorAll('#home-tiles .c-tile'));
    expect(tiles.map((t) => [text(t.querySelector('.c-tile__label')), text(t.querySelector('.c-tile__value'))])).toEqual([
      ['Open vulnerabilities', '12'],
      ['Items with an open vulnerability', '7'],
      ['Known exploited', '3'],
      ['Reach a critical item or service', '5'],
    ]);
    const links = tiles.map((t) => t.querySelector('a')?.getAttribute('href'));
    expect(links).toEqual(['/vulnerabilities', '/vulnerabilities', '/vulnerabilities?kev=yes', '/vulnerabilities?criticality=critical']);
    // Each number is named by its label, not only by where it is.
    const first = tiles[0].querySelector('a');
    expect(el.querySelector(`#${first?.getAttribute('aria-describedby')}`)?.textContent).toBe('Open vulnerabilities');
    // The default filters of the page: no decision, status or organization filter.
    expect(vulns.asked).toContainEqual({ limit: 1 });
    expect(vulns.asked).toContainEqual({ kev: true, limit: 1 });
    expect(vulns.asked).toContainEqual({ criticality: 'critical', limit: 1 });
  });

  it('shows the business services at risk in a table with a caption', async () => {
    const vulns = new FakeVulns();
    const el = await openHome(['rssi'], vulns);
    const table = el.querySelector('#home-services');
    expect(text(table?.querySelector('caption') ?? null)).toContain('Business services that the most urgent vulnerabilities put at risk');
    const rows = Array.from(table?.querySelectorAll('tbody tr') ?? []).map((r) => text(r));
    expect(rows[0]).toContain('Payments');
    expect(rows[0]).toContain('CVE-2021-44228 known exploited');
    expect(rows[1]).toContain('Trade reporting');
    expect(vulns.detailsAsked).toEqual(['CVE-2021-44228', 'CVE-2023-44487']);
    expect(text(el.querySelector('#home-services-note'))).toBe('From the 2 most urgent vulnerabilities that reach a business service.');
  });

  it('shows the line of the feeds, and no banner when they are fresh', async () => {
    const el = await openHome(['rssi']);
    expect(text(el.querySelector('#home-feeds-line'))).toBe(
      'Vulnerability data: OSV, Maven of 2026-12-10 06:00 UTC; CISA KEV of 2026-12-10 06:00 UTC.',
    );
    expect(el.querySelector('.c-banner')).toBeNull();
  });

  it('turns the line into a warning banner that names a late feed, with the link to the feeds', async () => {
    const feeds = new FakeFeeds();
    feeds.list = [feed('osv-maven', 'OSV, Maven'), feed('kev', 'CISA KEV', { stale_since: '2026-12-11T00:00:00Z' })];
    const el = await openHome(['rssi'], new FakeVulns(), feeds);
    const banner = el.querySelector('#home-feeds-late');
    expect(banner?.classList).toContain('c-banner--warning');
    expect(text(banner)).toContain('The vulnerability data may be out of date. CISA KEV: no successful import for 48 hours.');
    expect(banner?.querySelector('a')?.getAttribute('href')).toBe('/feeds');
    expect(text(el.querySelector('#home-feeds-line'))).toContain('CISA KEV of');
  });

  it('says the next step when nothing is open, no service is at risk, or no feed is on', async () => {
    const vulns = new FakeVulns();
    vulns.total = 0;
    vulns.items = [];
    const feeds = new FakeFeeds();
    feeds.list = [feed('kev', 'CISA KEV', { enabled: false })];
    const el = await openHome(['rssi'], vulns, feeds);
    expect(text(el.querySelector('#home-exposure-section'))).toContain('No open vulnerability on the items you may read.');
    expect(text(el.querySelector('#home-services-section'))).toContain('No business service you may read depends on an item with an open vulnerability.');
    expect(text(el.querySelector('#home-feeds'))).toContain('No vulnerability feed is on');
    expect(el.querySelector('#home-feeds a')?.getAttribute('href')).toBe('/feeds');
    expect(text(el.querySelector('#home-trend-section'))).toContain('No day counted yet.');
    expect(vulns.detailsAsked).toEqual([]);
  });

  it('shows the error of a block in that block only', async () => {
    const vulns = new FakeVulns();
    vulns.fail = 'trend';
    const feeds = new FakeFeeds();
    feeds.list = new ApiError(500, 'x');
    const el = await openHome(['rssi'], vulns, feeds);
    expect(text(el.querySelector('#home-trend-section [role=alert]'))).toBe(
      'The open exposures over time could not be loaded: the server answered with an error (503).',
    );
    expect(text(el.querySelector('#home-feeds [role=alert]'))).toContain('The state of the feeds could not be loaded');
    expect(el.querySelectorAll('#home-tiles .c-tile').length).toBe(4);
  });

  it('prints the page', async () => {
    const print = vi.spyOn(window, 'print').mockImplementation(() => undefined);
    const el = await openHome(['rssi']);
    (el.querySelector('#print-home') as HTMLButtonElement).click();
    expect(print).toHaveBeenCalledTimes(1);
    print.mockRestore();
  });
});

describe('the Security blocks of Home: services beyond the page looked in', () => {
  it('does not say that no service is at risk when it looked at only part of the open vulnerabilities', async () => {
    const vulns = new FakeVulns();
    vulns.total = 80;
    vulns.items = [ranked('CVE-2024-0001', { service_criticality: null }), ranked('CVE-2024-0002', { service_criticality: null })];
    const el = await openHome(['rssi'], vulns);
    const block = text(el.querySelector('#home-services-section'));
    expect(block).toContain('None of the 2 most urgent vulnerabilities reaches a business service you may read.');
    expect(block).not.toContain('No business service you may read depends on');
    expect(el.querySelector('#home-services-section a')?.getAttribute('href')).toBe('/vulnerabilities');
    expect(vulns.detailsAsked).toEqual([]);
  });
});
