import { TestBed } from '@angular/core/testing';
import { Router, UrlSerializer } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { ExposedPage, OrganizationNode, Trend, VulnerabilityDetail, VulnerabilityPage } from './api';
import { FeedsApi } from './feeds-api';
import { OrgScope, ScopedUrlSerializer } from './org-scope';
import { PatchesApi } from './patches-api';
import { DataQuality, QualityRulePage } from './quality';
import { QualityApi } from './quality-api';
import { FakeApi, providers, settled } from './testing';
import { CveDetail, Vulnerabilities } from './vulnerabilities';
import { OrganizationFilter, RankedQuery, VulnerabilitiesApi, orgQuery } from './vulnerabilities-api';

// UX plan step U18: the vulnerability pages send the organization scope of the address to the API.

const R = '0190a000-0000-7000-8000-00000000000a';
const H = '0190a000-0000-7000-8000-00000000000b';

class FakeVulns {
  ranks: RankedQuery[] = [];
  trends: OrganizationFilter[] = [];
  details: OrganizationFilter[] = [];
  exposedFilters: OrganizationFilter[] = [];
  ranked(query: RankedQuery): Promise<VulnerabilityPage> {
    this.ranks.push(query);
    return Promise.resolve({ total: 0, items_exposed: 0, limit: 50, offset: 0, reach_computed_at: null, feeds: [], items: [] } as unknown as VulnerabilityPage);
  }
  trend(filter: OrganizationFilter): Promise<Trend> {
    this.trends.push(filter);
    return Promise.reject(new Error('no trend here'));
  }
  detail(_code: string, filter: OrganizationFilter): Promise<VulnerabilityDetail> {
    this.details.push(filter);
    return Promise.reject(new Error('no detail here'));
  }
  exposed(_code: string, filter: OrganizationFilter): Promise<ExposedPage> {
    this.exposedFilters.push(filter);
    return Promise.resolve({ code: 'CVE-2021-44228', total: 0, limit: 50, offset: 0, items: [] } as unknown as ExposedPage);
  }
}

class Api extends FakeApi {
  organizationTree(): Promise<OrganizationNode[]> {
    return Promise.resolve([]);
  }
}

async function open(url: string, fake: FakeVulns) {
  localStorage.clear();
  TestBed.configureTestingModule({
    providers: [
      ...providers(new Api()),
      { provide: UrlSerializer, useClass: ScopedUrlSerializer },
      { provide: VulnerabilitiesApi, useValue: fake },
      { provide: FeedsApi, useValue: { feeds: () => Promise.resolve([]) } },
      { provide: PatchesApi, useValue: { patches: () => Promise.reject(new Error('none')) } },
    ],
  });
  TestBed.inject(OrgScope).follow(TestBed.inject(Router));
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

describe('the vulnerability pages and the organization scope', () => {
  it('give the scope to the API only when there is one', () => {
    expect(orgQuery({})).toEqual({});
    expect(orgQuery({ scope: [] })).toEqual({});
    expect(orgQuery({ organization: R, scope: [H] })).toEqual({ organization: R, include_sub_organizations: true, scope: [H] });
  });

  it('send the scope of the address with the list and its trend', async () => {
    const fake = new FakeVulns();
    await open(`/vulnerabilities?org=${R},${H}`, fake);
    expect(fake.ranks.at(-1)?.scope).toEqual([R, H]);
    expect(fake.trends.at(-1)?.scope).toEqual([R, H]);
  });

  it('send it from the page of a CVE, and a new scope reads the page again', async () => {
    const fake = new FakeVulns();
    const { harness } = await open(`/vulnerabilities/CVE-2021-44228?org=${R}`, fake);
    expect(fake.details.at(-1)?.scope).toEqual([R]);
    expect(fake.exposedFilters.at(-1)?.scope).toEqual([R]);
    TestBed.inject(OrgScope).take([H]);
    await TestBed.inject(Router).navigate([], { queryParams: { org: H }, queryParamsHandling: 'merge' });
    await settled(harness.fixture);
    expect(fake.details.at(-1)?.scope).toEqual([H]);
  });
});

class FakeQuality {
  calls: unknown[][] = [];
  rules(organization: string | null, scope?: string[]) {
    this.calls.push(['rules', organization, scope]);
    return Promise.resolve({ day: null, items: [] });
  }
  summary(organization: string | null, days: number, scope?: string[]) {
    this.calls.push(['summary', organization, scope]);
    return Promise.resolve({ day: null, checked: 0, errors: 0, rules: [], organizations: [], trend: [] });
  }
  rule(code: string, organization: string | null, scope?: string[]) {
    this.calls.push(['rule', code, scope]);
    return Promise.reject(new Error('no rule here'));
  }
  items(code: string, organization: string | null, limit: number, offset: number, scope?: string[]) {
    this.calls.push(['items', code, scope]);
    return Promise.reject(new Error('no items here'));
  }
}

describe('data quality and the organization scope', () => {
  async function openQuality(url: string, fake: FakeQuality) {
    localStorage.clear();
    TestBed.configureTestingModule({
      providers: [...providers(new Api()), { provide: UrlSerializer, useClass: ScopedUrlSerializer }, { provide: QualityApi, useValue: fake }],
    });
    TestBed.inject(OrgScope).follow(TestBed.inject(Router));
    const harness = await RouterTestingHarness.create();
    if (url.startsWith('/quality/rules/')) {
      await harness.navigateByUrl(url, QualityRulePage);
    } else {
      await harness.navigateByUrl(url, DataQuality);
    }
    await settled(harness.fixture);
  }

  it('sends the scope with the counts', async () => {
    const fake = new FakeQuality();
    await openQuality(`/quality?org=${R}`, fake);
    expect(fake.calls).toContainEqual(['rules', null, [R]]);
    expect(fake.calls).toContainEqual(['summary', null, [R]]);
  });

  it('sends it with the rule and its items', async () => {
    const rule = new FakeQuality();
    await openQuality(`/quality/rules/application-without-owner?org=${H}`, rule);
    expect(rule.calls).toContainEqual(['rule', 'application-without-owner', [H]]);
    expect(rule.calls).toContainEqual(['items', 'application-without-owner', [H]]);
  });
});
