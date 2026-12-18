import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, UrlSerializer } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { ClassRights, ExposedPage, Me, MyOrganizations, OrganizationNode, PatchItems, Trend, VulnerabilityDetail, VulnerabilityPage } from './api';
import { Auth } from './auth';
import { FeedsApi } from './feeds-api';
import { OrgScope, ScopedUrlSerializer } from './org-scope';
import { PatchDetail } from './patches';
import { PatchesApi } from './patches-api';
import { DataQuality, QualityRulePage } from './quality';
import { QualityApi } from './quality-api';
import { FakeApi, providers, settled } from './testing';
import { CveDetail, Vulnerabilities } from './vulnerabilities';
import { OrganizationFilter, RankedQuery, VulnerabilitiesApi, orgQuery } from './vulnerabilities-api';

// UX plan step U18: the vulnerability pages send the organization scope of the address to the API.

const R = '0190a000-0000-7000-8000-00000000000a';
const H = '0190a000-0000-7000-8000-00000000000b';
const E = '0190a000-0000-7000-8000-00000000000c';
const GONE = '0190a000-0000-7000-8000-0000000000ff';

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

function node(id: string, name: string): OrganizationNode {
  return { id, name, parent_id: null, depth: 0, active: true, children: 0, teams: 0, people: 0 };
}

/**
 * A person who reads Retail and Health (not Energy): the scope applies only when its control is drawn (review of U18),
 * so these pages are opened as this person.
 */
class Api extends FakeApi {
  myRights(): Promise<ClassRights[]> {
    return Promise.resolve([]);
  }
  myOrganizations(): Promise<MyOrganizations> {
    return Promise.resolve({
      checked: true,
      all: false,
      default_organization_id: null,
      organizations: [
        { id: R, name: 'Retail', level: 'read', granted: true, shared_read: false },
        { id: H, name: 'Health', level: 'read', granted: true, shared_read: false },
      ],
    });
  }
  organizationTree(): Promise<OrganizationNode[]> {
    return Promise.resolve([node(R, 'Retail'), node(H, 'Health'), node(E, 'Energy')]);
  }
}

function signedIn() {
  const user = signal<Me | null>({ auth_mode: 'oidc', subject: 's-1', preferred_username: 'olga', name: 'Olga', roles: ['it-manager'] });
  return {
    provide: Auth,
    useValue: { mode: signal('oidc'), status: signal('ready'), user, error: signal<string | null>(null), canWrite: computed(() => false), displayName: computed(() => 'Olga'), signOut: vi.fn(), signInAgain: vi.fn() },
  };
}

class FakePatches {
  filters: OrganizationFilter[] = [];
  patches() {
    return Promise.reject(new Error('none'));
  }
  patchItems(code: string, filter: OrganizationFilter): Promise<PatchItems> {
    this.filters.push(filter);
    return Promise.reject(new Error(`no items for ${code} here`));
  }
}

async function open(url: string, fake: FakeVulns, patches = new FakePatches()) {
  localStorage.clear();
  TestBed.configureTestingModule({
    providers: [
      ...providers(new Api()),
      signedIn(),
      { provide: UrlSerializer, useClass: ScopedUrlSerializer },
      { provide: VulnerabilitiesApi, useValue: fake },
      { provide: FeedsApi, useValue: { feeds: () => Promise.resolve([]) } },
      { provide: PatchesApi, useValue: patches },
    ],
  });
  TestBed.inject(OrgScope).follow(TestBed.inject(Router));
  const harness = await RouterTestingHarness.create();
  if (url.startsWith('/patches/')) {
    await harness.navigateByUrl(url, PatchDetail);
  } else if (url.startsWith('/vulnerabilities/')) {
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

  it('send it from the page of an advisory, and a new scope or another organization reads the page again', async () => {
    const patches = new FakePatches();
    const { harness } = await open(`/patches/RHSA-2024:0001?org=${R}`, new FakeVulns(), patches);
    expect(patches.filters.at(-1)?.scope).toEqual([R]);
    const router = TestBed.inject(Router);
    TestBed.inject(OrgScope).take([H]);
    await router.navigate([], { queryParams: { org: H }, queryParamsHandling: 'merge' });
    await settled(harness.fixture);
    expect(patches.filters.at(-1)?.scope).toEqual([H]);
    // Back from an advisory opened with another organization: only the query changes.
    await router.navigate([], { queryParams: { organization: H }, queryParamsHandling: 'merge' });
    await settled(harness.fixture);
    expect(patches.filters.at(-1)).toEqual({ organization: H, subOrganizations: true, scope: [H] });
    const calls = patches.filters.length;
    await router.navigate([], { queryParams: { other: 'x' }, queryParamsHandling: 'merge' });
    await settled(harness.fixture);
    expect(patches.filters.length).toBe(calls); // the same filter: no new call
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
      providers: [...providers(new Api()), signedIn(), { provide: UrlSerializer, useClass: ScopedUrlSerializer }, { provide: QualityApi, useValue: fake }],
    });
    TestBed.inject(OrgScope).follow(TestBed.inject(Router));
    const harness = await RouterTestingHarness.create();
    if (url.startsWith('/quality/rules/')) {
      await harness.navigateByUrl(url, QualityRulePage);
    } else {
      await harness.navigateByUrl(url, DataQuality);
    }
    await settled(harness.fixture);
    await settled(harness.fixture);
    return harness.routeNativeElement as HTMLElement;
  }

  function options(el: HTMLElement): string[] {
    const select = el.querySelector<HTMLSelectElement>('form[aria-label="Choose the organization"] select');
    return [...(select?.options ?? [])].map((o) => `${o.selected ? '*' : ''}${(o.textContent ?? '').trim()}`);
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

  it('keeps an organization outside the scope in its select, by its name (a link of Home)', async () => {
    const el = await openQuality(`/quality?org=${R}&organization=${E}`, new FakeQuality());
    expect(options(el)).toEqual(['All organizations shown', 'Retail', '*Energy (outside the organizations shown)']);
  });

  it('says "another organization" only for one it does not know', async () => {
    const el = await openQuality(`/quality?org=${R}&organization=${GONE}`, new FakeQuality());
    expect(options(el)).toEqual(['All organizations shown', 'Retail', '*Another organization (inactive or unknown)']);
  });
});
