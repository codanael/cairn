import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { ExposedItem, ExposedPage, Feed, Me, VulnerabilityDetail, VulnerabilityPage } from './api';
import { ApiError } from './api.service';
import { Auth, WRITER_ROLES } from './auth';
import { exportFileName, exposedCsv, fixLines, fixText, ownersCsv } from './cve-export';
import { FeedsApi } from './feeds-api';
import { NAV_ITEMS, groupOf } from './nav-items';
import { belowPlaceholder } from './software';
import { FakeApi, providers, settled } from './testing';
import { QUICK_FILTERS, defaultScope, moreCount, moreOf, percentOf, rankedQueryOf, scopeOf, weekAgo } from './vuln-filters';
import { CveDetail, Vulnerabilities } from './vulnerabilities';
import { OrganizationFilter, RankedQuery, VulnerabilitiesApi } from './vulnerabilities-api';

// UX plan step U14, security triage: the quick filters and "More filters" of the Vulnerabilities page in the address,
// the default by profile, the line of the feeds on three pages, the order of the CVE page and its folded parts, its
// exports, Software under Security for the Security profile, and the worked example of "Below version".

function params(query: string) {
  const p = new URLSearchParams(query);
  return { get: (name: string) => p.get(name) };
}

function fakeAuth(roles: string[] | null) {
  const user = signal<Me | null>(roles === null ? null : { auth_mode: 'oidc', subject: 's-1', preferred_username: 'ed', name: 'Ed Example', roles });
  return {
    mode: signal<'open' | 'oidc'>(roles === null ? 'open' : 'oidc'),
    status: signal('ready'),
    user,
    error: signal<string | null>(null),
    canWrite: computed(() => (roles ?? []).some((r) => WRITER_ROLES.includes(r))),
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

class FakeFeeds {
  list: Feed[] = [feed('osv-maven', 'OSV, Maven'), feed('kev', 'CISA KEV')];
  feeds(): Promise<Feed[]> {
    return Promise.resolve(this.list);
  }
}

function item(id: string, name: string, extra: Partial<ExposedItem> = {}): ExposedItem {
  return {
    id: Number(id.replace(/\D/g, '')) || 1,
    ci: { id, name, class_code: 'application', class_label: 'Application', organization_id: 'o-1', organization_name: 'Retail', criticality: 'high' },
    contact: { name: 'Olivia Owner', kind: 'person', role: 'owner', role_label: 'Owner' },
    opened_at: '2026-12-10T08:00:00Z',
    to_check: false,
    exact: true,
    reasons: [
      {
        purl: 'pkg:maven/org.apache.logging.log4j/log4j-core',
        version: '2.14.1',
        result: 'affected',
        feed: 'osv-maven',
        fixed_version: '2.15.0',
        exact: true,
        list_id: 3,
        source: 'sbom-upload',
        source_label: 'SBOM upload',
      },
    ],
    reach_criticality: 'critical',
    service_criticality: 'critical',
    may_decide: true,
    ...extra,
  };
}

function detail(): VulnerabilityDetail {
  return {
    code: 'CVE-2021-44228',
    summary: 'Remote code injection in Log4j',
    severity: 'critical',
    cvss_score: 10,
    cvss_vector: null,
    published: null,
    modified: null,
    withdrawn: false,
    kev_added: '2021-12-10',
    kev_due: null,
    kev_ransomware: null,
    epss_score: 0.94,
    epss_percentile: 0.99,
    epss_as_of: null,
    links: [{ type: 'ADVISORY', url: 'https://example.test/advisory' }],
    aliases: [],
    statements: [],
    feeds: [],
    exposed_items: 2,
    to_check: 0,
    organizations: [],
    reach_criticality: 'critical',
    impacted: 1,
    hidden: 0,
    services: [{ id: 's-1', name: 'online-shop', criticality: 'critical', depth: 1, organization_id: 'o-1', organization_name: 'Retail' }],
    services_total: 1,
  };
}

class FakeVulns {
  queries: RankedQuery[] = [];
  exposedCalls: [number, number][] = [];
  all = [item('c-1', 'shop-app'), item('c-2', '=cmd-app', { contact: null })];
  page: VulnerabilityPage = { total: 0, items_exposed: 0, limit: 50, offset: 0, reach_computed_at: null, feeds: [], items: [] };
  ranked(query: RankedQuery): Promise<VulnerabilityPage> {
    this.queries.push(query);
    return Promise.resolve(this.page);
  }
  trend(): Promise<{ days: [] }> {
    return Promise.resolve({ days: [] });
  }
  detail(): Promise<VulnerabilityDetail> {
    return Promise.resolve(detail());
  }
  exposed(_code: string, _filter: OrganizationFilter, limit: number, offset: number): Promise<ExposedPage> {
    this.exposedCalls.push([limit, offset]);
    return Promise.resolve({ code: 'CVE-2021-44228', total: this.all.length, limit, offset, items: this.all.slice(offset, offset + Math.min(limit, 1)) });
  }
  decisions(): Promise<{ total: number; limit: number; offset: number; items: [] }> {
    return Promise.resolve({ total: 0, limit: 50, offset: 0, items: [] });
  }
}

async function open(url: string, roles: string[] | null, vulns = new FakeVulns(), feeds = new FakeFeeds()) {
  TestBed.configureTestingModule({
    providers: [
      ...providers(new FakeApi()),
      { provide: Auth, useValue: fakeAuth(roles) },
      { provide: VulnerabilitiesApi, useValue: vulns },
      { provide: FeedsApi, useValue: feeds },
    ],
  });
  const harness = await RouterTestingHarness.create();
  if (url.startsWith('/vulnerabilities/')) {
    await harness.navigateByUrl(url, CveDetail);
  } else {
    await harness.navigateByUrl(url, Vulnerabilities);
  }
  for (let i = 0; i < 3; i++) {
    await settled(harness.fixture);
    await new Promise((done) => setTimeout(done));
  }
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement, vulns };
}

function text(el: Element | null): string {
  return el?.textContent?.replace(/\s+/g, ' ').trim() ?? '';
}

describe('Triage filters in the address (vuln-filters.ts)', () => {
  const today = new Date('2026-12-16T09:00:00Z');

  it('maps each quick filter to the query of the ranked list', () => {
    expect(QUICK_FILTERS.map((f) => f.label)).toEqual(['Known exploited', 'Reaches a critical service', 'No decision yet', 'New this week']);
    expect(rankedQueryOf(params('kev=yes'), ['security'], today)).toEqual(expect.objectContaining({ kev: true }));
    expect(rankedQueryOf(params('service=critical'), ['security'], today)).toEqual(expect.objectContaining({ service: 'critical' }));
    expect(rankedQueryOf(params('undecided=yes'), ['security'], today)).toEqual(expect.objectContaining({ undecided: true }));
    expect(rankedQueryOf(params('new=week'), ['security'], today)).toEqual(expect.objectContaining({ openedSince: '2026-12-09' }));
    const none = rankedQueryOf(params(''), ['security'], today);
    expect(none).toEqual(expect.objectContaining({ kev: false, status: 'all' }));
    expect(Object.keys(none)).not.toContain('service');
    expect(Object.keys(none)).not.toContain('mine');
    expect(weekAgo(new Date('2026-03-03T23:59:00Z'))).toBe('2026-02-24');
  });

  it('reads "More filters" and counts its choices; a wrong value is no choice', () => {
    const m = moreOf(params('severity=high&epss_min=10&epss_max=90&feed=osv-maven&decision=all&status=exact&organization=o-1'));
    expect(moreCount(m)).toBe(7);
    expect(rankedQueryOf(params('epss_min=10&epss_max=90&feed=osv-maven'), [], today)).toEqual(
      expect.objectContaining({ epssMin: 0.1, epssMax: 0.9, feed: 'osv-maven' }),
    );
    expect(moreCount(moreOf(params('severity=urgent&epss_min=200&feed=No%20Such&status=x')))).toBe(0);
    expect(percentOf('')).toBeNull();
    expect(percentOf('-1')).toBeNull();
    expect(percentOf('5.5')).toBe(5.5);
  });

  it('gives an editor their own items by default, and Security every item', () => {
    expect(defaultScope(['editor'])).toBe('mine');
    expect(defaultScope(['security'])).toBe('all');
    expect(defaultScope(['editor', 'security'])).toBe('all');
    expect(defaultScope(['everything'])).toBe('all');
    expect(scopeOf(params(''), ['editor'])).toBe('mine');
    expect(scopeOf(params('items=all'), ['editor'])).toBe('all');
    expect(scopeOf(params('items=mine'), ['security'])).toBe('mine');
    expect(rankedQueryOf(params(''), ['editor'], today)).toEqual(expect.objectContaining({ mine: true }));
  });
});

describe('Vulnerabilities page as a triage list', () => {
  it('shows the four quick filters as toggles and keeps each in the address', async () => {
    const { harness, el, vulns } = await open('/vulnerabilities', ['rssi']);
    const toggles = [...el.querySelectorAll<HTMLInputElement>('#vuln-quick input[type=checkbox]')];
    expect(toggles.map((t) => text(t.parentElement))).toEqual(['Known exploited', 'Reaches a critical service', 'No decision yet', 'New this week']);
    expect(toggles.every((t) => !t.checked)).toBe(true);
    const router = TestBed.inject(Router);
    toggles[1].click();
    await settled(harness.fixture);
    expect(router.url).toBe('/vulnerabilities?service=critical');
    expect(vulns.queries.at(-1)).toEqual(expect.objectContaining({ service: 'critical' }));
    el.querySelector<HTMLInputElement>('#quick-undecided')?.click();
    await settled(harness.fixture);
    expect(router.url).toContain('undecided=yes');
    expect(el.querySelector<HTMLInputElement>('#quick-service')?.checked).toBe(true);
    el.querySelector<HTMLInputElement>('#quick-service')?.click();
    await settled(harness.fixture);
    expect(router.url).toBe('/vulnerabilities?undecided=yes');
  });

  it('folds the other filters behind "More filters", open when the address holds one', async () => {
    let page = await open('/vulnerabilities', ['rssi']);
    const more = page.el.querySelector<HTMLDetailsElement>('#vuln-more');
    expect(more?.open).toBe(false);
    expect(text(more?.querySelector('summary') ?? null)).toBe('More filters');
    expect(text(more)).toContain('Severity');
    expect(text(more)).toContain('EPSS from (%)');
    expect([...(more?.querySelectorAll('#vuln-feed option') ?? [])].map((o) => text(o))).toEqual(['Any feed', 'OSV, Maven']);
    expect(more?.querySelector('a[href="/software"]')).not.toBeNull();
    TestBed.resetTestingModule();
    page = await open('/vulnerabilities?severity=high&epss_min=50', ['rssi']);
    const folded = page.el.querySelector<HTMLDetailsElement>('#vuln-more');
    expect(folded?.open).toBe(true);
    expect(text(folded?.querySelector('summary') ?? null)).toBe('More filters (2)');
    expect(page.vulns.queries.at(-1)).toEqual(expect.objectContaining({ severity: 'high', epssMin: 0.5 }));
    expect(page.el.querySelector('#vuln-clear')?.getAttribute('href')).toBe('/vulnerabilities');
  });

  it('clears the filters and goes back to the first page', async () => {
    const page = await open('/vulnerabilities?severity=high&kev=yes&offset=50', ['rssi']);
    expect(page.vulns.queries.at(-1)).toEqual(expect.objectContaining({ severity: 'high', offset: 50 }));
    expect(page.el.querySelector('#vuln-clear')?.getAttribute('href')).toBe('/vulnerabilities');
    page.el.querySelector<HTMLAnchorElement>('#vuln-clear')?.click();
    await settled(page.harness.fixture);
    expect(TestBed.inject(Router).url).toBe('/vulnerabilities');
    expect(page.vulns.queries.at(-1)).toEqual(expect.objectContaining({ severity: undefined, offset: 0 }));
  });

  it('opens on "My items" for an editor and on every item for Security; the choice is in the address', async () => {
    let page = await open('/vulnerabilities', ['product-owner']);
    expect(page.vulns.queries.at(-1)).toEqual(expect.objectContaining({ mine: true }));
    expect(page.el.querySelector<HTMLSelectElement>('#vuln-items')?.value).toBe('mine');
    expect(text(page.el.querySelector('header'))).toContain('On your items.');
    const select = page.el.querySelector<HTMLSelectElement>('#vuln-items');
    if (select) {
      select.value = 'all';
      select.dispatchEvent(new Event('change'));
    }
    await settled(page.harness.fixture);
    expect(TestBed.inject(Router).url).toBe('/vulnerabilities?items=all');
    expect(Object.keys(page.vulns.queries.at(-1) ?? {})).not.toContain('mine');
    TestBed.resetTestingModule();
    page = await open('/vulnerabilities', ['rssi']);
    expect(Object.keys(page.vulns.queries.at(-1) ?? {})).not.toContain('mine');
    TestBed.resetTestingModule();
    // Sign-in off: no person, so no choice and every item.
    page = await open('/vulnerabilities?items=mine', null);
    expect(page.el.querySelector('#vuln-items')).toBeNull();
    expect(Object.keys(page.vulns.queries.at(-1) ?? {})).not.toContain('mine');
  });

  it('shows the line of the feeds in the header, and a banner when a feed is late', async () => {
    let page = await open('/vulnerabilities', ['rssi']);
    expect(text(page.el.querySelector('header #vulns-feeds-line'))).toBe('Vulnerability data: OSV, Maven of 2026-12-10 06:00 UTC; CISA KEV of 2026-12-10 06:00 UTC.');
    expect(page.el.querySelector('.c-banner')).toBeNull();
    TestBed.resetTestingModule();
    const late = new FakeFeeds();
    late.list = [feed('osv-maven', 'OSV, Maven', { last_import: { state: 'failed' } as Feed['last_import'] })];
    page = await open('/vulnerabilities', ['rssi'], new FakeVulns(), late);
    expect(text(page.el.querySelector('#vulns-feeds-late'))).toContain('OSV, Maven: the last import failed.');
    expect(page.el.querySelector('#vulns-feeds-late a')?.getAttribute('href')).toBe('/feeds');
  });
});

describe('Page of a CVE, by the question', () => {
  it('puts "are we hit", then where, then what to do, then the folded parts', async () => {
    const { el } = await open('/vulnerabilities/CVE-2021-44228', ['rssi']);
    expect(el.querySelector('header #cve-feeds-line')).not.toBeNull();
    const order = [...el.querySelectorAll('#vulnerability-why, #at-risk, #exposed, #decisions, #fix, #patches, #feeds-fold, #references-fold')].map((e) => e.id);
    expect(order).toEqual(['vulnerability-why', 'at-risk', 'exposed', 'decisions', 'fix', 'patches', 'feeds-fold', 'references-fold']);
    expect(text(el.querySelector('#fixed-versions'))).toBe('log4j-core: fixed in 2.15.0.');
    const folds = [...el.querySelectorAll<HTMLDetailsElement>('details.c-cve__fold')];
    expect(folds.map((d) => [text(d.querySelector('summary')), d.open])).toEqual([
      ['What the feeds say', false],
      ['References', false],
    ]);
    // A writer ticks items and records one decision for all of them (the API takes a list).
    expect(el.querySelector('[aria-label="Choose shop-app"]')).not.toBeNull();
    const menu = [...el.querySelectorAll('#cve-more [role=menuitem]')].map((b) => text(b));
    expect(menu).toEqual(['Export the exposed items', 'Export the owners']);
  });

  it('opens the folded parts to print, then prints', async () => {
    const print = vi.spyOn(window, 'print').mockImplementation(() => undefined);
    const { harness, el } = await open('/vulnerabilities/CVE-2021-44228', ['rssi']);
    let opened: boolean[] = [];
    print.mockImplementation(() => {
      opened = [...el.querySelectorAll<HTMLDetailsElement>('details.c-cve__fold')].map((d) => d.open);
    });
    el.querySelector<HTMLButtonElement>('#print-cve')?.click();
    await settled(harness.fixture);
    await new Promise((done) => setTimeout(done));
    expect(print).toHaveBeenCalledTimes(1);
    expect(opened).toEqual([true, true]);
    await settled(harness.fixture);
    expect([...el.querySelectorAll<HTMLDetailsElement>('details.c-cve__fold')].map((d) => d.open)).toEqual([false, false]);
    print.mockRestore();
  });

  it('exports every exposed item and the owners, page by page', async () => {
    const url = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:x');
    const names: string[] = [];
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      names.push(this.download);
    });
    const { harness, el, vulns } = await open('/vulnerabilities/CVE-2021-44228', ['rssi']);
    vulns.exposedCalls = [];
    el.querySelector<HTMLButtonElement>('#export-exposed')?.click();
    await settled(harness.fixture);
    await new Promise((done) => setTimeout(done));
    expect(vulns.exposedCalls).toEqual([
      [500, 0],
      [500, 1],
    ]);
    el.querySelector<HTMLButtonElement>('#export-owners')?.click();
    await settled(harness.fixture);
    await new Promise((done) => setTimeout(done));
    expect(names).toEqual(['exposed-cve-2021-44228.csv', 'owners-cve-2021-44228.csv']);
    const [exposed, owners] = await Promise.all(url.mock.calls.map((c) => (c[0] as Blob).text()));
    expect(exposed).toContain('shop-app');
    expect(exposed).toContain("'=cmd-app");
    expect(owners.split('\r\n')[1]).toBe('Olivia Owner,Person,Owner,shop-app,Application,Retail,CVE-2021-44228');
    click.mockRestore();
    url.mockRestore();
  });

  it('says when an export fails', async () => {
    const vulns = new FakeVulns();
    const { harness, el } = await open('/vulnerabilities/CVE-2021-44228', ['rssi'], vulns);
    vulns.exposed = () => Promise.reject(new ApiError(500, 'x'));
    el.querySelector<HTMLButtonElement>('#export-owners')?.click();
    await settled(harness.fixture);
    await new Promise((done) => setTimeout(done));
    await settled(harness.fixture);
    expect(text(el.querySelector('#export-error'))).toContain('The exposed items could not be loaded');
  });
});

describe('Files and words of the CVE page (cve-export.ts)', () => {
  it('writes the exposed items and the owners as CSV, safe from formulas', () => {
    const items = [item('c-2', 'zeta-app', { contact: null }), item('c-1', '+app', { decision: { status: 'mitigated', justification: null, expires_at: '2027-01-01T00:00:00Z' } as ExposedItem['decision'] })];
    const exposed = exposedCsv('CVE-1', items).split('\r\n');
    expect(exposed[0]).toBe('﻿Vulnerability,Item,Class,Organization,Criticality,Owner,Owner role,Versions,Found on,Decision');
    expect(exposed[2]).toContain("'+app");
    expect(exposed[2]).toContain('log4j-core 2.14.1 (fixed in 2.15.0)');
    expect(exposed[2]).toContain('Mitigated until 2027-01-01');
    const owners = ownersCsv('CVE-1', items).split('\r\n');
    expect(owners[1].startsWith('Olivia Owner,Person,Owner,')).toBe(true);
    expect(owners[2].startsWith(',,,zeta-app')).toBe(true);
    expect(exportFileName('owners', 'GHSA-jfh8:x')).toBe('owners-ghsa-jfh8-x.csv');
  });

  it('says the fixed versions of each package', () => {
    const toCheck = item('c-3', 'x', { reasons: [{ ...item('c', 'y').reasons[0], result: 'to_check', fixed_version: null }] });
    const other = item('c-4', 'z', { reasons: [{ ...item('c', 'y').reasons[0], fixed_version: '2.12.2' }] });
    const lines = fixLines([item('c-1', 'a'), toCheck, other]);
    expect(lines.map(fixText)).toEqual(['log4j-core: fixed in 2.15.0 or 2.12.2; some versions to check or with no fix known.']);
    expect(fixLines([])).toEqual([]);
  });
});

describe('Software under Security for the Security profile', () => {
  const software = NAV_ITEMS.find((i) => i.label === 'Software');

  it('moves only in the short navigation of Security', () => {
    expect(software).toBeDefined();
    if (!software) return;
    expect(groupOf(software, ['security'], false)).toBe('Security');
    expect(groupOf(software, ['data-care'], false)).toBe('Inventory');
    expect(groupOf(software, ['security', 'data-care'], false)).toBe('Inventory');
    expect(groupOf(software, ['security'], true)).toBe('Inventory');
    expect(groupOf(software, ['everything'], false)).toBe('Inventory');
  });

  it('keeps Feeds with the sources, out of the Security group', () => {
    expect(NAV_ITEMS.find((i) => i.label === 'Feeds')?.group).toBe('Sources');
    expect(NAV_ITEMS.filter((i) => i.group === 'Security').map((i) => i.label)).toEqual(['Vulnerabilities', 'Patches']);
  });

  it('gives "Below version" a worked example', () => {
    expect(belowPlaceholder('pkg:maven/org.apache.logging.log4j/log4j-core')).toBe('For example 2.17.0: the items with log4j-core before 2.17.0');
    expect(belowPlaceholder('pkg:npm/lodash@4.17.20')).toBe('For example 2.17.0: the items with lodash before 2.17.0');
  });
});
