import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { CiVulnerabilities, Exposure, ExposureReason, VulnerabilityInfo } from './api';
import { client } from './api/client.gen';
import { ApiError } from './api.service';
import { CiDetail } from './ci-detail';
import { countsText, epssText, feedsText, kevText, reasonText, severityText, stateText } from './ci-vulnerabilities';
import { FakeApi, providers, settled } from './testing';
import { VulnerabilitiesApi, VulnerabilityQuery } from './vulnerabilities-api';

function vuln(extra: Partial<VulnerabilityInfo> = {}): VulnerabilityInfo {
  return {
    code: 'CVE-2021-44228',
    summary: 'Remote code injection in Log4j',
    severity: 'critical',
    cvss_score: 10,
    cvss_vector: 'CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H',
    published: '2021-12-10T00:40:56Z',
    withdrawn: false,
    kev_added: '2021-12-10',
    kev_due: '2021-12-24',
    kev_ransomware: true,
    epss_score: 0.97565,
    epss_percentile: 0.99,
    ...extra,
  };
}

function reason(extra: Partial<ExposureReason> = {}): ExposureReason {
  return {
    purl: 'pkg:maven/org.apache.logging.log4j/log4j-core',
    version: '2.14.1',
    result: 'affected',
    feed: 'osv-maven',
    fixed_version: '2.15.0',
    exact: true,
    list_id: 4,
    source: 'sbom-upload',
    source_label: 'SBOM upload',
    ...extra,
  };
}

function exposure(id: number, extra: Partial<Exposure> = {}): Exposure {
  return {
    id,
    ci: {
      id: '1',
      name: 'shop',
      class_code: 'application',
      class_label: 'Application',
      organization_id: 'o1',
      organization_name: 'Retail',
      criticality: 'high',
    },
    depth: 0,
    vulnerability: vuln(),
    opened_at: '2026-12-01T09:00:00Z',
    closed_at: null,
    close_reason: null,
    to_check: false,
    exact: true,
    reasons: [reason()],
    ...extra,
  };
}

function answer(items: Exposure[], extra: Partial<CiVulnerabilities> = {}): CiVulnerabilities {
  return {
    ci_id: '1',
    dependencies: false,
    state: 'open',
    hidden_dependencies: 0,
    open: items.filter((e) => e.closed_at === null).length,
    to_check: items.filter((e) => e.closed_at === null && e.to_check).length,
    total: items.length,
    limit: 50,
    offset: 0,
    feeds: [{ code: 'osv-maven', label: 'OSV, Maven', data_date: '2026-12-10T06:00:00Z' }],
    items,
    ...extra,
  };
}

class FakeVulnerabilities {
  calls: [string, VulnerabilityQuery][] = [];
  reply: CiVulnerabilities | ApiError = answer([exposure(1)]);

  ciVulnerabilities(ciId: string, query: VulnerabilityQuery = {}): Promise<CiVulnerabilities> {
    this.calls.push([ciId, query]);
    if (this.reply instanceof ApiError) return Promise.reject(this.reply);
    if (query.dependencies) {
      return Promise.resolve(
        answer([exposure(1), exposure(2, { depth: 1, ci: { ...exposure(2).ci, id: '7', name: 'shop-image' } })], {
          dependencies: true,
          hidden_dependencies: 2,
        }),
      );
    }
    return Promise.resolve(this.reply);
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

async function open(fake: FakeVulnerabilities) {
  localStorage.clear();
  TestBed.configureTestingModule({ providers: [...providers(new Api()), { provide: VulnerabilitiesApi, useValue: fake }] });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl('/cis/1', CiDetail);
  await wait(harness);
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

async function wait(harness: RouterTestingHarness): Promise<void> {
  for (let i = 0; i < 3; i++) {
    await new Promise((resolve) => setTimeout(resolve));
    await settled(harness.fixture);
  }
}

function rows(el: HTMLElement): string[][] {
  return [...el.querySelectorAll('#vulnerabilities tbody tr')].map((r) =>
    [...r.querySelectorAll('td')].map((c) => c.textContent?.replace(/\s+/g, ' ').trim() ?? ''),
  );
}

describe('vulnerability helpers', () => {
  it('say the severity, the KEV date and the EPSS score in words', () => {
    expect(severityText(vuln())).toBe('Critical, 10.0');
    expect(severityText(vuln({ severity: null, cvss_score: 6.1 }))).toBe('6.1');
    expect(severityText(vuln({ severity: 'high', cvss_score: null }))).toBe('High');
    expect(severityText(vuln({ severity: null, cvss_score: null }))).toBe('Not given');
    expect(kevText(vuln())).toBe('Since 2021-12-10');
    expect(kevText(vuln({ kev_added: null }))).toBe('');
    expect(epssText(vuln())).toBe('98 %');
    expect(epssText(vuln({ epss_score: 0.0123 }))).toBe('1.2 %');
    expect(epssText(vuln({ epss_score: null }))).toBe('');
  });

  it('say why, and never call a version that cannot be compared safe', () => {
    expect(reasonText(reason())).toBe('org.apache.logging.log4j/log4j-core 2.14.1, fixed in 2.15.0');
    expect(reasonText(reason({ fixed_version: null }))).toBe('org.apache.logging.log4j/log4j-core 2.14.1, no fixed version known');
    expect(reasonText(reason({ result: 'to_check', version: null }))).toBe(
      'org.apache.logging.log4j/log4j-core no version given (to check: the version cannot be compared)',
    );
  });

  it('say the state, the counts and the date of the data', () => {
    expect(stateText(exposure(1))).toBe('Open');
    expect(stateText(exposure(1, { to_check: true }))).toBe('To check');
    expect(stateText(exposure(1, { closed_at: '2026-12-02T00:00:00Z', close_reason: 'fixed' }))).toBe('Closed: the version changed');
    expect(stateText(exposure(1, { closed_at: '2026-12-02T00:00:00Z', close_reason: 'item_gone' }))).toBe(
      'Closed: the item is retired or deleted',
    );
    expect(countsText(answer([exposure(1), exposure(2, { to_check: true })]))).toBe('2 open, 1 to check.');
    expect(countsText(answer([]))).toBe('No open vulnerability.');
    expect(feedsText([{ code: 'a', label: 'OSV, Maven', data_date: '2026-12-10T06:00:00Z' }, { code: 'b', label: 'OSV, npm', data_date: null }])).toBe(
      'OSV, Maven: data of 2026-12-10; OSV, npm: no data yet',
    );
  });
});

describe('VulnerabilitiesApi', () => {
  beforeEach(() => client.setConfig({ baseUrl: 'http://cairn.test' }));
  afterEach(() => {
    client.setConfig({ baseUrl: '' });
    vi.restoreAllMocks();
  });

  it('asks for the open exposures, and for the dependencies only when asked', async () => {
    const reply = () => new Response(JSON.stringify(answer([])), { status: 200, headers: { 'Content-Type': 'application/json' } });
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(() => Promise.resolve(reply()));
    await new VulnerabilitiesApi().ciVulnerabilities('c-1');
    await new VulnerabilitiesApi().ciVulnerabilities('c-1', { dependencies: true, state: 'all', offset: 50 });
    const urls = fetch.mock.calls.map((c) => new URL((c[0] as Request).url));
    expect(urls[0].pathname).toBe('/cis/c-1/vulnerabilities');
    expect(urls[0].searchParams.get('state')).toBe('open');
    expect(urls[0].searchParams.has('include')).toBe(false);
    expect(urls[1].searchParams.get('include')).toBe('dependencies');
    expect(urls[1].searchParams.get('state')).toBe('all');
    expect(urls[1].searchParams.get('offset')).toBe('50');
  });
});

describe('Vulnerabilities section of the item page', () => {
  it('lists the open vulnerabilities with why and since when', async () => {
    const fake = new FakeVulnerabilities();
    const { el } = await open(fake);
    expect(el.querySelector('#vulnerability-counts')?.textContent).toContain('1 open.');
    expect(rows(el)).toEqual([
      [
        'CVE-2021-44228 Remote code injection in Log4j',
        'Critical, 10.0',
        'Since 2021-12-10',
        '98 %',
        'org.apache.logging.log4j/log4j-core 2.14.1, fixed in 2.15.0',
        'Open Since 2026-12-01',
      ],
    ]);
    expect(el.textContent).toContain('OSV, Maven: data of 2026-12-10');
    expect(fake.calls).toContainEqual(['1', { dependencies: false, state: 'open', limit: 50 }]);
  });

  it('shows what the item depends on, with the item and a count of hidden items', async () => {
    const fake = new FakeVulnerabilities();
    const { harness, el } = await open(fake);
    const box = el.querySelector<HTMLInputElement>('#vu-deps');
    box!.checked = true;
    box!.dispatchEvent(new Event('change'));
    await wait(harness);
    expect(fake.calls.at(-1)?.[1].dependencies).toBe(true);
    const found = rows(el);
    expect(found.map((r) => r[4])).toEqual(['This item', 'shop-image']);
    expect(el.querySelector<HTMLAnchorElement>('#vulnerabilities a')?.getAttribute('href')).toBe('/cis/7');
    expect(el.textContent).toContain('2 items it depends on belong to organizations you may not read.');
  });

  it('shows closed periods with their reason, and says when nothing is open', async () => {
    const fake = new FakeVulnerabilities();
    fake.reply = answer([]);
    const { harness, el } = await open(fake);
    expect(el.querySelector('#vulnerability-counts')?.textContent).toContain('No open vulnerability.');
    expect(el.textContent).toContain('No vulnerability to show.');
    fake.reply = answer([exposure(3, { closed_at: '2026-12-05T00:00:00Z', close_reason: 'fixed', reasons: [] })]);
    const select = el.querySelector<HTMLSelectElement>('#vu-state');
    select!.value = 'closed';
    select!.dispatchEvent(new Event('change'));
    await wait(harness);
    expect(fake.calls.at(-1)?.[1].state).toBe('closed');
    expect(rows(el)[0][5]).toBe('Closed: the version changed 2026-12-01 to 2026-12-05');
  });

  it('keeps the answer of the last choice when an older answer comes later', async () => {
    const fake = new FakeVulnerabilities();
    const { harness, el } = await open(fake);
    // The answer for "all" is slow; the answer for "closed", asked after it, comes first.
    let slow: (value: CiVulnerabilities) => void = () => undefined;
    const late = new Promise<CiVulnerabilities>((resolve) => (slow = resolve));
    const closed = answer([exposure(3, { closed_at: '2026-12-05T00:00:00Z', close_reason: 'fixed', reasons: [] })]);
    const replies = [late, Promise.resolve(closed)];
    fake.ciVulnerabilities = (ciId: string, query: VulnerabilityQuery = {}) => {
      fake.calls.push([ciId, query]);
      return replies.shift()!;
    };
    const select = el.querySelector<HTMLSelectElement>('#vu-state');
    select!.value = 'all';
    select!.dispatchEvent(new Event('change'));
    select!.value = 'closed';
    select!.dispatchEvent(new Event('change'));
    await wait(harness);
    slow(answer([exposure(1), exposure(4)]));
    await wait(harness);
    expect(rows(el).map((r) => r[5])).toEqual(['Closed: the version changed 2026-12-01 to 2026-12-05']);
  });

  it('says in words when the vulnerabilities cannot be loaded', async () => {
    const fake = new FakeVulnerabilities();
    fake.reply = new ApiError(500, 'boom');
    const { el } = await open(fake);
    expect([...el.querySelectorAll('[role=alert]')].map((a) => a.textContent?.trim())).toContain(
      'The vulnerabilities of this item could not be loaded: the server answered with an error (500).',
    );
  });
});
