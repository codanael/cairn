import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { CiFixes, PackageFix, PatchItems, PatchPage, PatchSummary } from './api';
import { client } from './api/client.gen';
import { ApiError } from './api.service';
import { CiDetail } from './ci-detail';
import { feedsLine, fixDetail, packageName, upgradeLine, upgradeText } from './ci-fixes';
import { CvePatches } from './cve-patches';
import { PatchDetail, Patches, patchFixesText } from './patches';
import { PatchQuery, PatchesApi } from './patches-api';
import { FakeApi, providers, settled } from './testing';

const LOG4J = 'pkg:maven/org.apache.logging.log4j/log4j-core';
const OPENSSL = 'pkg:rpm/redhat/openssl-libs?distro=rhel-9.0';

function vuln(code: string, fixed: string | null, extra: object = {}) {
  return { code, severity: 'critical' as const, cvss_score: 10, kev_added: null, to_check: false, fixed_version: fixed, fixed_by_upgrade: fixed !== null, ...extra };
}

function pkg(extra: Partial<PackageFix> = {}): PackageFix {
  return {
    purl: LOG4J,
    ecosystem: 'maven',
    namespace: 'org.apache.logging.log4j',
    name: 'log4j-core',
    distro: '',
    version: '2.14.1',
    upgrade_to: '2.17.1',
    fixes: 2,
    no_fix: 0,
    to_check: 0,
    vulnerabilities: [vuln('CVE-2021-44228', '2.15.0', { kev_added: '2021-12-10' }), vuln('CVE-2021-45046', '2.16.0')],
    ...extra,
  };
}

function summary(code: string, extra: Partial<PatchSummary> = {}): PatchSummary {
  return {
    code,
    title: null,
    url: `https://access.redhat.com/errata/${code}`,
    released: '2023-02-28T00:00:00Z',
    feed: 'redhat-vex',
    items: 2,
    vulnerabilities: 1,
    known_exploited: 0,
    severity: 'high',
    packages: ['openssl', 'openssl-libs'],
    ...extra,
  };
}

const FEEDS = [{ code: 'redhat-vex', label: 'Red Hat CSAF VEX', data_date: '2026-12-10T06:00:00Z' }];

class FakePatches {
  fixes: CiFixes | ApiError = {
    ci_id: '1',
    open: 3,
    packages_total: 2,
    packages: [pkg(), pkg({ purl: OPENSSL, name: 'openssl-libs', version: '1:3.0.1-43.el9_0', upgrade_to: null, fixes: 0, no_fix: 1, vulnerabilities: [vuln('CVE-2099-3000', null)] })],
    patches: [
      {
        code: 'RHSA-2023:0946',
        title: null,
        url: 'https://access.redhat.com/errata/RHSA-2023:0946',
        released: '2023-02-28T00:00:00Z',
        feed: 'redhat-vex',
        vulnerabilities: ['CVE-2023-0286'],
        packages: [{ purl: OPENSSL, version: '1:3.0.1-43.el9_0', fixed_version: '1:3.0.1-47.el9_1' }],
      },
    ],
    feeds: FEEDS,
  };
  queries: PatchQuery[] = [];
  itemCalls: [string, number][] = [];
  page: PatchPage = { total: 2, items_missing: 3, limit: 50, offset: 0, feeds: FEEDS, items: [summary('RHSA-2023:0946', { known_exploited: 1 }), summary('RHSA-2023:1405', { items: 1, packages: ['openssl'] })] };
  items: PatchItems | ApiError = {
    patch: { code: 'RHSA-2023:0946', title: 'Important: openssl security update', url: 'https://access.redhat.com/errata/RHSA-2023:0946', released: '2023-02-28T00:00:00Z', feed: 'redhat-vex' },
    vulnerabilities: [{ code: 'CVE-2023-0286', severity: 'high', cvss_score: 7.4, kev_added: null }],
    total: 1,
    limit: 50,
    offset: 0,
    items: [
      {
        ci: { id: 'h1', name: 'host-old', class_code: 'server', class_label: 'Server', organization_id: 'o1', organization_name: 'Retail', criticality: 'high' },
        vulnerabilities: ['CVE-2023-0286'],
        packages: [{ purl: OPENSSL, version: '1:3.0.1-43.el9_0', fixed_version: '1:3.0.1-47.el9_1' }],
      },
    ],
  };

  ciFixes(): Promise<CiFixes> {
    return this.fixes instanceof ApiError ? Promise.reject(this.fixes) : Promise.resolve(this.fixes);
  }
  patches(query: PatchQuery): Promise<PatchPage> {
    this.queries.push(query);
    return Promise.resolve(this.page);
  }
  patchItems(code: string, _filter: unknown, _limit: number, offset: number): Promise<PatchItems> {
    this.itemCalls.push([code, offset]);
    return this.items instanceof ApiError ? Promise.reject(this.items) : Promise.resolve(this.items);
  }
}

class Api extends FakeApi {
  organizationTree(): Promise<never[]> {
    return Promise.resolve([]);
  }
  classLifecycleTransitions(): Promise<{ defined_on: null; transitions: never[] }> {
    return Promise.resolve({ defined_on: null, transitions: [] });
  }
}

async function open(url: string, fake: FakePatches) {
  localStorage.clear();
  TestBed.configureTestingModule({ providers: [...providers(new Api()), { provide: PatchesApi, useValue: fake }] });
  const harness = await RouterTestingHarness.create();
  if (url.startsWith('/cis/')) {
    await harness.navigateByUrl(url, CiDetail);
  } else if (url.startsWith('/patches/')) {
    await harness.navigateByUrl(url, PatchDetail);
  } else {
    await harness.navigateByUrl(url, Patches);
  }
  for (let i = 0; i < 3; i++) {
    await new Promise((resolve) => setTimeout(resolve));
    await settled(harness.fixture);
  }
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

function rows(el: HTMLElement, selector: string): string[][] {
  return [...el.querySelectorAll(selector)].map((r) => [...r.querySelectorAll('th, td')].map((c) => c.textContent?.replace(/\s+/g, ' ').trim() ?? ''));
}

describe('fix helpers', () => {
  it('say which upgrade fixes how many vulnerabilities, and when no fix is known', () => {
    expect(upgradeText(pkg())).toBe('Upgrade to 2.17.1 fixes 2 vulnerabilities.');
    expect(upgradeText(pkg({ fixes: 1, no_fix: 1 }))).toBe('Upgrade to 2.17.1 fixes 1 of 2 vulnerabilities. No fixed version is known for 1.');
    expect(upgradeText(pkg({ upgrade_to: null, fixes: 0, no_fix: 2 }))).toBe('No fixed version is known for its 2 vulnerabilities.');
    expect(upgradeText(pkg({ upgrade_to: null, fixes: 0, no_fix: 1, vulnerabilities: [vuln('CVE-1', null)] }))).toBe(
      'No fixed version is known for its 1 vulnerability.',
    );
  });

  it('write the vulnerabilities, upgrades, feeds and advisories in words', () => {
    expect(fixDetail(vuln('CVE-2021-44228', '2.15.0', { kev_added: '2021-12-10' }))).toBe(', known exploited, fixed in 2.15.0');
    expect(fixDetail(vuln('CVE-1', null, { to_check: true }))).toBe(', no fixed version known (to check: the version cannot be compared)');
    expect(packageName(LOG4J)).toBe('org.apache.logging.log4j/log4j-core');
    expect(upgradeLine({ purl: OPENSSL, version: '1:3.0.1-43.el9_0', fixed_version: '1:3.0.1-47.el9_1' })).toBe(
      'redhat/openssl-libs 1:3.0.1-43.el9_0 to 1:3.0.1-47.el9_1',
    );
    expect(feedsLine(FEEDS)).toBe('Data of the feeds: Red Hat CSAF VEX of 2026-12-10.');
    expect(feedsLine([])).toBe('No feed that gives fixed versions is on.');
    expect(patchFixesText(summary('X', { vulnerabilities: 3, known_exploited: 1, severity: 'critical' }))).toBe(
      '3 vulnerabilities, 1 known exploited. Highest severity: Critical.',
    );
    expect(patchFixesText(summary('X', { severity: null }))).toBe('1 vulnerability.');
  });
});

describe('PatchesApi', () => {
  beforeEach(() => client.setConfig({ baseUrl: 'http://cairn.test' }));
  afterEach(() => {
    client.setConfig({ baseUrl: '' });
    vi.restoreAllMocks();
  });

  it('sends the queries of the reads', async () => {
    const reply = () => Promise.resolve(new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } }));
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(reply);
    const api = new PatchesApi();
    await api.ciFixes('c-1');
    await api.patches({ vulnerability: 'CVE-2023-0286', q: ' rhsa ', organization: 'o1', subOrganizations: false });
    await api.patchItems('RHSA-2023:0946', {}, 50, 50);
    const urls = fetch.mock.calls.map((c) => decodeURIComponent((c[0] as Request).url));
    expect(urls).toEqual([
      'http://cairn.test/cis/c-1/fixes',
      'http://cairn.test/patches?organization=o1&include_sub_organizations=false&vulnerability=CVE-2023-0286&q=rhsa&limit=50&offset=0',
      'http://cairn.test/patches/items?id=RHSA-2023:0946&limit=50&offset=50',
    ]);
  });
});

describe('Fixes section of the item page', () => {
  it('says which upgrade fixes the vulnerabilities, when no fix is known, and lists the missing advisories', async () => {
    const { el } = await open('/cis/1', new FakePatches());
    expect(rows(el, '#fixes tbody tr')).toEqual([
      [
        'org.apache.logging.log4j/log4j-core',
        '2.14.1',
        'Upgrade to 2.17.1 fixes 2 vulnerabilities.',
        'CVE-2021-44228, known exploited, fixed in 2.15.0CVE-2021-45046, fixed in 2.16.0',
      ],
      ['redhat/openssl-libs?distro=rhel-9.0', '1:3.0.1-43.el9_0', 'No fixed version is known for its 1 vulnerability.', 'CVE-2099-3000, no fixed version known'],
    ]);
    expect(rows(el, '#missing-patches tbody tr')).toEqual([
      ['RHSA-2023:0946', '2023-02-28', 'CVE-2023-0286', 'redhat/openssl-libs 1:3.0.1-43.el9_0 to 1:3.0.1-47.el9_1'],
    ]);
    expect(el.querySelector('#missing-patches a')?.getAttribute('href')).toBe('/patches/RHSA-2023:0946');
    expect(el.textContent).toContain('Data of the feeds: Red Hat CSAF VEX of 2026-12-10.');
  });

  it('says when there is nothing to fix, and when the fixes cannot be loaded', async () => {
    const fake = new FakePatches();
    fake.fixes = { ci_id: '1', open: 0, packages_total: 0, packages: [], patches: [], feeds: [] };
    const { el } = await open('/cis/1', fake);
    expect(el.querySelector('#fixes-none')?.textContent).toContain('No package of this item has an open vulnerability.');
    expect(el.querySelector('#patches-none')?.textContent).toContain('No advisory of a vendor is known to be missing on this item.');
    TestBed.resetTestingModule();

    const broken = new FakePatches();
    broken.fixes = new ApiError(500, 'boom');
    const { el: el2 } = await open('/cis/1', broken);
    expect(el2.textContent).toContain('The fixes of this item could not be loaded');
  });
});

describe('Patches page', () => {
  it('lists the advisories items miss with the counts, and passes the filters', async () => {
    const fake = new FakePatches();
    const { el } = await open('/patches?vulnerability=CVE-2023-0286&q=rhsa', fake);
    expect(el.querySelector('h1')?.textContent).toBe('Patches');
    expect(el.querySelector('.count')?.textContent).toContain('Showing 1–2 of 2, missed by 3 items');
    expect(rows(el, '#patch-list tbody tr')).toEqual([
      ['RHSA-2023:0946', '2023-02-28', '2', '1 vulnerability, 1 known exploited. Highest severity: High.', 'openssl, openssl-libs'],
      ['RHSA-2023:1405', '2023-02-28', '1', '1 vulnerability. Highest severity: High.', 'openssl'],
    ]);
    expect(fake.queries[0]).toEqual(jasmineLike({ vulnerability: 'CVE-2023-0286', q: 'rhsa', offset: 0 }));
    expect(el.querySelector('#vulnerability-filter')?.textContent).toContain('Only the advisories that fix CVE-2023-0286.');
  });

  it('says when no item misses an advisory', async () => {
    const fake = new FakePatches();
    fake.page = { total: 0, items_missing: 0, limit: 50, offset: 0, feeds: FEEDS, items: [] };
    const { el } = await open('/patches', fake);
    expect(el.querySelector('.count')?.textContent).toContain('No item you may read misses an advisory.');
    expect(el.querySelector('#patch-list')).toBeNull();
  });
});

describe('Page of one advisory', () => {
  it('lists what it fixes and the items that miss it', async () => {
    const fake = new FakePatches();
    const { el } = await open('/patches/RHSA-2023%3A0946', fake);
    expect(fake.itemCalls).toEqual([['RHSA-2023:0946', 0]]);
    expect(el.querySelector('h1')?.textContent).toBe('RHSA-2023:0946');
    expect(el.textContent).toContain('Important: openssl security update');
    expect(el.querySelector('#patch-vulnerabilities')?.textContent?.replace(/\s+/g, ' ')).toContain('CVE-2023-0286 , High');
    expect(rows(el, '#patch-items tbody tr')).toEqual([
      ['host-old', 'Server', 'Retail', 'High', 'redhat/openssl-libs 1:3.0.1-43.el9_0 to 1:3.0.1-47.el9_1', 'CVE-2023-0286'],
    ]);
  });

  it('says when no feed has the advisory', async () => {
    const fake = new FakePatches();
    fake.items = new ApiError(404, 'advisory not found');
    const { el } = await open('/patches/RHSA-1999%3A1', fake);
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('No feed Cairn reads has this advisory.');
  });
});

describe('Patches section of the CVE page', () => {
  it('lists the advisories that fix the vulnerability, for the organization chosen', async () => {
    const fake = new FakePatches();
    TestBed.configureTestingModule({ providers: [...providers(new Api()), { provide: PatchesApi, useValue: fake }] });
    const fixture = TestBed.createComponent(CvePatches);
    fixture.componentRef.setInput('code', 'CVE-2023-0286');
    fixture.componentRef.setInput('filter', { organization: 'o1' });
    await settled(fixture);
    await new Promise((resolve) => setTimeout(resolve));
    await settled(fixture);
    const el = fixture.nativeElement as HTMLElement;
    expect(fake.queries[0]).toEqual({ organization: 'o1', vulnerability: 'CVE-2023-0286', limit: 20 });
    expect(rows(el, '#cve-patches tbody tr')).toEqual([
      ['RHSA-2023:0946', '2023-02-28', '2'],
      ['RHSA-2023:1405', '2023-02-28', '1'],
    ]);

    fake.page = { total: 0, items_missing: 0, limit: 20, offset: 0, feeds: FEEDS, items: [] };
    fixture.componentRef.setInput('code', 'CVE-2021-44228');
    await settled(fixture);
    await new Promise((resolve) => setTimeout(resolve));
    await settled(fixture);
    expect(el.querySelector('#cve-patches-none')?.textContent).toContain('No item you may read misses an advisory of a vendor that fixes it.');
  });
});

/** The keys of `expected` are in `actual` with these values. */
function jasmineLike(expected: Record<string, unknown>) {
  return expect.objectContaining(expected);
}
