import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { ExposedItem, ExposedPage, FeedStatement, OrganizationNode, RankedVulnerability, VulnerabilityDetail, VulnerabilityPage as Page } from './api';
import { client } from './api/client.gen';
import { FeedsApi } from './feeds-api';
import { ApiError } from './api.service';
import { FakeApi, providers, settled } from './testing';
import {
  CveDetail,
  Vulnerabilities,
  contactText,
  epssPercent,
  exposedVersions,
  freshnessText,
  itemsText,
  rangeText,
  reachText,
  reachWord,
  scoreText,
  statementPackage,
  statementVersions,
  whyText,
} from './vulnerabilities';
import { OrganizationFilter, RankedQuery, VulnerabilitiesApi } from './vulnerabilities-api';

function ranked(extra: Partial<RankedVulnerability> = {}): RankedVulnerability {
  return {
    code: 'CVE-2021-44228',
    summary: 'Remote code injection in Log4j',
    severity: 'critical',
    cvss_score: 10,
    published: '2021-12-10T00:00:00Z',
    withdrawn: false,
    kev_added: '2021-12-10',
    kev_due: '2021-12-24',
    kev_ransomware: true,
    epss_score: 0.94358,
    epss_percentile: 0.99956,
    items: 12,
    to_check: 0,
    reach_criticality: 'critical',
    service_criticality: 'critical',
    ...extra,
  };
}

function exposedItem(extra: Partial<ExposedItem> = {}): ExposedItem {
  return {
    id: 7,
    ci: {
      id: 'c-1',
      name: 'shop-app',
      class_code: 'application',
      class_label: 'Application',
      organization_id: 'o-1',
      organization_name: 'Retail',
      criticality: 'high',
    },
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
    ...extra,
  };
}

function statement(extra: Partial<FeedStatement> = {}): FeedStatement {
  return {
    feed: 'osv-maven',
    feed_label: 'OSV, Maven',
    data_date: '2026-12-10T06:00:00Z',
    doc_key: 'GHSA-jfh8-c2jp-5v3q',
    ecosystem: 'maven',
    namespace: 'org.apache.logging.log4j',
    name: 'log4j-core',
    distro: '',
    cpe_vendor: null,
    cpe_product: null,
    status: 'affected',
    ranges: [{ introduced: '2.13.0', fixed: '2.15.0', last_affected: null }],
    ...extra,
  };
}

function detail(extra: Partial<VulnerabilityDetail> = {}): VulnerabilityDetail {
  return {
    code: 'CVE-2021-44228',
    summary: 'Remote code injection in Log4j',
    severity: 'critical',
    cvss_score: 10,
    cvss_vector: 'CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H',
    published: '2021-12-10T00:00:00Z',
    modified: null,
    withdrawn: false,
    kev_added: '2021-12-10',
    kev_due: '2021-12-24',
    kev_ransomware: true,
    epss_score: 0.94358,
    epss_percentile: 0.99956,
    epss_as_of: '2026-12-09',
    links: [{ type: 'ADVISORY', url: 'https://example.test/advisory' }],
    aliases: ['GHSA-jfh8-c2jp-5v3q'],
    statements: [statement()],
    feeds: [{ code: 'osv-maven', label: 'OSV, Maven', data_date: '2026-12-10T06:00:00Z' }],
    exposed_items: 1,
    to_check: 0,
    organizations: [{ id: 'o-1', name: 'Retail', items: 1 }],
    reach_criticality: 'critical',
    impacted: 2,
    hidden: 3,
    services: [{ id: 's-1', name: 'online-shop', criticality: 'critical', depth: 1, organization_id: 'o-1', organization_name: 'Retail' }],
    services_total: 1,
    ...extra,
  };
}

class FakeVulnerabilities {
  queries: RankedQuery[] = [];
  detailCalls: [string, OrganizationFilter][] = [];
  exposedCalls: [string, OrganizationFilter, number, number][] = [];
  page: Page | ApiError = {
    total: 2,
    items_exposed: 13,
    limit: 50,
    offset: 0,
    reach_computed_at: '2026-12-10T02:40:00Z',
    feeds: [{ code: 'osv-maven', label: 'OSV, Maven', data_date: '2026-12-10T06:00:00Z' }],
    items: [ranked(), ranked({ code: 'CVE-2099-0001', summary: null, kev_added: null, reach_criticality: null, service_criticality: null, items: 1, epss_score: null, severity: null, cvss_score: null })],
  };
  found: VulnerabilityDetail | ApiError = detail();
  exposedPage: ExposedPage = { code: 'CVE-2021-44228', total: 2, limit: 50, offset: 0, items: [exposedItem()] };

  ranked(query: RankedQuery): Promise<Page> {
    this.queries.push(query);
    return this.page instanceof ApiError ? Promise.reject(this.page) : Promise.resolve(this.page);
  }
  detail(code: string, filter: OrganizationFilter): Promise<VulnerabilityDetail> {
    this.detailCalls.push([code, filter]);
    return this.found instanceof ApiError ? Promise.reject(this.found) : Promise.resolve(this.found);
  }
  exposed(code: string, filter: OrganizationFilter, limit: number, offset: number): Promise<ExposedPage> {
    this.exposedCalls.push([code, filter, limit, offset]);
    const items = offset === 0 ? [exposedItem()] : [exposedItem({ id: 8, ci: { ...exposedItem().ci, id: 'c-2', name: 'other-app' }, contact: null })];
    return Promise.resolve({ ...this.exposedPage, offset, items });
  }
}

class Api extends FakeApi {
  orgs: OrganizationNode[] = [
    { id: 'o-1', name: 'Retail', parent_id: null, depth: 0, active: true } as OrganizationNode,
    { id: 'o-2', name: 'Health', parent_id: null, depth: 0, active: true } as OrganizationNode,
  ];
  organizationTree(): Promise<OrganizationNode[]> {
    return Promise.resolve(this.orgs);
  }
}

async function open(url: string, fake: FakeVulnerabilities, api = new Api()) {
  // (UX plan U14) The pages show the line of the feeds: no feed answers here.
  const feeds = { feeds: () => Promise.resolve([]) };
  TestBed.configureTestingModule({ providers: [...providers(api), { provide: VulnerabilitiesApi, useValue: fake }, { provide: FeedsApi, useValue: feeds }] });
  const harness = await RouterTestingHarness.create();
  if (url.startsWith('/vulnerabilities/')) {
    await harness.navigateByUrl(url, CveDetail);
  } else {
    await harness.navigateByUrl(url, Vulnerabilities);
  }
  await settled(harness.fixture);
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

function rows(el: HTMLElement, selector: string): string[][] {
  return [...el.querySelectorAll(selector)].map((r) => [...r.querySelectorAll('th, td')].map((c) => c.textContent?.replace(/\s+/g, ' ').trim() ?? ''));
}

describe('CVE page helpers', () => {
  it('say why a vulnerability ranks where it does, in words', () => {
    expect(whyText(ranked())).toBe('Known exploited. Reaches a critical business service. 12 items.');
    expect(whyText(ranked({ kev_added: null, service_criticality: null, reach_criticality: 'high', items: 1, to_check: 1 }))).toBe(
      'Reaches an item of high criticality. 1 item, 1 to check.',
    );
    expect(reachText(null, null)).toBe('Reaches no item with a criticality.');
    // The rank follows the highest criticality reached: a less critical service never stands in its place.
    expect(reachText('critical', 'high')).toBe('Reaches an item of critical criticality and a high business service.');
    expect(whyText(ranked({ kev_added: null, reach_criticality: 'critical', service_criticality: 'low', items: 1 }))).toBe(
      'Reaches an item of critical criticality and a low business service. 1 item.',
    );
    expect(reachWord({ reach_criticality: 'critical', service_criticality: 'critical' })).toBe('A critical business service');
    expect(reachWord({ reach_criticality: 'critical', service_criticality: 'medium' })).toBe('Critical');
    expect(reachWord({ reach_criticality: null, service_criticality: null })).toBe('No criticality');
    expect(itemsText(2, 0)).toBe('2 items.');
  });

  it('say scores, ranges and versions in words', () => {
    expect(scoreText({ severity: 'critical', cvss_score: 10 })).toBe('Critical, 10.0');
    expect(scoreText({ severity: null, cvss_score: null })).toBe('Not given');
    expect(epssPercent(0.94358)).toBe('94 %');
    expect(epssPercent(0.0143)).toBe('1.4 %');
    expect(epssPercent(null)).toBe('');
    expect(rangeText({ introduced: '2.13.0', fixed: '2.15.0', last_affected: null })).toBe('from 2.13.0, before 2.15.0');
    expect(rangeText({ introduced: '0', fixed: null, last_affected: '2.1.0' })).toBe('up to 2.1.0');
    expect(rangeText({ introduced: null, fixed: null, last_affected: null })).toBe('every version');
    expect(statementPackage(statement())).toBe('log4j-core (maven, org.apache.logging.log4j)');
    expect(statementVersions(statement({ status: 'not_affected' }))).toBe('Not affected, says the vendor');
    expect(statementVersions(statement({ ranges: [] }))).toBe('Every version (no range given)');
    expect(exposedVersions(exposedItem())).toEqual(['log4j-core 2.14.1, fixed in 2.15.0']);
    expect(contactText(exposedItem())).toBe('Olivia Owner (Owner)');
    expect(contactText(exposedItem({ contact: null }))).toBe('');
  });
});

describe('VulnerabilitiesApi', () => {
  beforeEach(() => client.setConfig({ baseUrl: 'http://cairn.test' }));
  afterEach(() => {
    client.setConfig({ baseUrl: '' });
    vi.restoreAllMocks();
  });

  it('sends the id of a vulnerability and the filters in the query string', async () => {
    const reply = () => Promise.resolve(new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } }));
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(reply);
    const api = new VulnerabilitiesApi();
    await api.ranked({ organization: 'o-1', subOrganizations: false, kev: true, criticality: 'high', status: 'to_check', q: ' log4j ' });
    await api.ranked();
    await api.detail('CVE-2021-44228', { organization: 'o-1' });
    await api.exposed('CVE-2021-44228', {}, 50, 50);
    const urls = fetch.mock.calls.map((c) => decodeURIComponent((c[0] as Request).url));
    expect(urls).toEqual([
      'http://cairn.test/vulnerabilities?organization=o-1&include_sub_organizations=false&kev=true&criticality=high&status=to_check&q=log4j&limit=50&offset=0',
      'http://cairn.test/vulnerabilities?limit=50&offset=0',
      'http://cairn.test/vulnerabilities/detail?id=CVE-2021-44228&organization=o-1&include_sub_organizations=true',
      'http://cairn.test/vulnerabilities/exposed?id=CVE-2021-44228&limit=50&offset=50',
    ]);
  });
});

describe('Vulnerabilities page', () => {
  it('lists the vulnerabilities ranked, each with why, and links to their page', async () => {
    const fake = new FakeVulnerabilities();
    const { el } = await open('/vulnerabilities', fake);
    expect(el.querySelector('h1')?.textContent).toBe('Vulnerabilities');
    expect(rows(el, '#vulnerability-list tbody tr')).toEqual([
      ['CVE-2021-44228Remote code injection in Log4j', 'Known exploited. Reaches a critical business service. 12 items.', 'Critical, 10.0', '94 %'],
      ['CVE-2099-0001', 'Reaches no item with a criticality. 1 item.', 'Not given', ''],
    ]);
    expect(el.querySelector('#vulnerability-list a')?.getAttribute('href')).toBe('/vulnerabilities/CVE-2021-44228');
    expect(el.textContent).toContain('Showing 1–2 of 2, on 13 items');
    expect(el.textContent).toContain('OSV, Maven: data of 2026-12-10');
    expect(el.textContent).toContain('computed on 2026-12-10 02:40 UTC');
    expect(fake.queries[0]).toEqual(expect.objectContaining({ status: 'all', kev: false, limit: 50, offset: 0, organization: undefined }));
  });

  it('reads its filters from the address and offers the organizations the user reads', async () => {
    const fake = new FakeVulnerabilities();
    const { el } = await open('/vulnerabilities?organization=o-2&sub=no&kev=yes&criticality=high&severity=critical&status=to_check&q=log4j&offset=50', fake);
    expect(fake.queries.at(-1)).toEqual({
      organization: 'o-2',
      subOrganizations: false,
      severity: 'critical',
      criticality: 'high',
      status: 'to_check',
      kev: true,
      q: 'log4j',
      limit: 50,
      offset: 50,
    });
    const options = [...el.querySelectorAll<HTMLOptionElement>('select option')].map((o) => o.textContent?.trim());
    expect(options).toContain('Retail');
    expect(options).toContain('Health');
    // The organization filter goes with the link to the page of a vulnerability.
    expect(el.querySelector('#vulnerability-list a')?.getAttribute('href')).toBe('/vulnerabilities/CVE-2021-44228?organization=o-2&sub=no');
  });

  it('hides the organization filter when the user reads one organization', async () => {
    const api = new Api();
    api.orgs = api.orgs.slice(0, 1);
    const { el } = await open('/vulnerabilities', new FakeVulnerabilities(), api);
    expect(el.textContent).not.toContain('All organizations');
  });

  it('says when nothing matches and when the list cannot be loaded', async () => {
    const empty = new FakeVulnerabilities();
    empty.page = { ...(empty.page as Page), total: 0, items_exposed: 0, items: [], reach_computed_at: null };
    expect((await open('/vulnerabilities', empty)).el.textContent).toContain('No vulnerability matches on the items you may read.');
    TestBed.resetTestingModule();
    const broken = new FakeVulnerabilities();
    broken.page = new ApiError(500, 'boom');
    const { el } = await open('/vulnerabilities', broken);
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('The list of vulnerabilities could not be loaded');
  });
});

describe('Page of a vulnerability', () => {
  it('shows the record, why, the services at risk, the hidden count, the exposed items and the feeds', async () => {
    const fake = new FakeVulnerabilities();
    const { el } = await open('/vulnerabilities/CVE-2021-44228', fake);
    expect(fake.detailCalls).toEqual([['CVE-2021-44228', {}]]);
    expect(el.querySelector('h1')?.textContent).toBe('CVE-2021-44228');
    expect(el.querySelector('#vulnerability-why')?.textContent).toBe('Known exploited. Reaches a critical business service. 1 item.');
    expect(el.textContent).toContain('Since 2021-12-10, fix due 2021-12-24, used by ransomware');
    expect(el.textContent).toContain('94 % on 2026-12-09');
    expect(el.textContent).toContain('GHSA-jfh8-c2jp-5v3q');
    expect(rows(el, '#services-at-risk tbody tr')).toEqual([['online-shop', 'Critical', 'Retail', '1']]);
    expect(el.querySelector('#hidden-items')?.textContent).toContain('3 other impacted items belong to organizations you may not read');
    expect(rows(el, '#exposed-items tbody tr')).toEqual([
      ['shop-app', 'Application', 'Retail', 'Olivia Owner (Owner)', 'log4j-core 2.14.1, fixed in 2.15.0', 'A critical business service', '2026-12-10'],
    ]);
    expect(rows(el, '#feed-statements tbody tr')).toEqual([
      ['OSV, MavenGHSA-jfh8-c2jp-5v3q', 'log4j-core (maven, org.apache.logging.log4j)', 'from 2.13.0, before 2.15.0', '2026-12-10'],
    ]);
    const reference = el.querySelector('a[rel="noopener noreferrer"]');
    expect(reference?.textContent).toBe('https://example.test/advisory');
    expect(reference?.getAttribute('target')).toBe('_blank');
  });

  it('opens an exposed item and a service at risk on their Security tab (UX plan 5.3)', async () => {
    const { el } = await open('/vulnerabilities/CVE-2021-44228', new FakeVulnerabilities());
    const hrefs = Array.from(el.querySelectorAll('#exposed-items a[href^="/cis/"], #services-at-risk a[href^="/cis/"]')).map((a) => a.getAttribute('href'));
    expect(hrefs.length).toBeGreaterThanOrEqual(2);
    for (const href of hrefs) {
      expect(href).toMatch(/^\/cis\/[^?]+\?tab=security$/);
    }
  });

  it('loads more exposed items, and keeps the organization filter', async () => {
    const fake = new FakeVulnerabilities();
    const { harness, el } = await open('/vulnerabilities/CVE-2021-44228?organization=o-1', fake);
    expect(fake.detailCalls.at(-1)).toEqual(['CVE-2021-44228', { organization: 'o-1', subOrganizations: true }]);
    expect(el.querySelector('#organization-filter')?.textContent).toContain('Only the items of the organization you chose.');
    [...el.querySelectorAll('button')].find((b) => b.textContent === 'Show more items')?.click();
    await settled(harness.fixture);
    await new Promise((resolve) => setTimeout(resolve));
    await settled(harness.fixture);
    expect(fake.exposedCalls.at(-1)).toEqual(['CVE-2021-44228', { organization: 'o-1', subOrganizations: true }, 50, 1]);
    expect(rows(el, '#exposed-items tbody tr').map((r) => r[0])).toEqual(['shop-app', 'other-app']);
  });

  it('says plainly when the vulnerability is not known, and names no hidden item', async () => {
    const fake = new FakeVulnerabilities();
    const feeds = [
      { code: 'osv-maven', label: 'OSV, Maven', last_success_at: '2026-12-10T06:00:00Z' },
      { code: 'kev', label: 'CISA KEV', last_success_at: null },
    ];
    fake.found = new ApiError(404, 'vulnerability not found', { detail: 'vulnerability not found', feeds });
    const { el } = await open('/vulnerabilities/CVE-1999-0001', fake);
    expect(el.querySelector('[role="alert"]')?.textContent).toBe('No feed Cairn reads knows this vulnerability.');
    expect(el.querySelector('#cve-unknown-feeds')?.textContent).toContain(
      'OSV, Maven last imported 2026-12-10 06:00 UTC; CISA KEV never imported.',
    );
    expect(freshnessText({ feeds: [] })).toBe('No vulnerability feed is on.');
    expect(freshnessText(null)).toBeNull();
    TestBed.resetTestingModule();
    const quiet = new FakeVulnerabilities();
    quiet.found = detail({ hidden: 0, services: [], services_total: 0, reach_criticality: null });
    const page = await open('/vulnerabilities/CVE-2021-44228', quiet);
    expect(page.el.querySelector('#hidden-items')).toBeNull();
    expect(page.el.textContent).toContain('No business service you may read depends on the exposed items.');
  });
});
