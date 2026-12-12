import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { Dashboard, DashboardList, DashboardSummary, Me, QualitySummary, SavedQuery, SavedQueryList } from './api';
import { ApiError } from './api.service';
import { App } from './app';
import { Auth, WRITER_ROLES } from './auth';
import { DashboardsApi } from './dashboards-api';
import { HOME_BLOCKS, homeBlocks } from './home-blocks';
import { NOT_IN_NAV } from './nav-items';
import { Profile } from './profile';
import { QualityApi } from './quality-api';
import { SavedQueriesApi } from './saved-queries-api';
import { ME, ME_WORDS, fromQuery, toQuery } from './search-query';
import { FakeApi, providers, settled } from './testing';

// UX plan steps U4 and U5: Home, its blocks per profile and their empty states; the link "Home"; `me` in a search.

function fakeAuth(roles: string[] | null, personId: string | null = 'p-1') {
  const user = signal<Me | null>(
    roles === null ? null : { auth_mode: 'oidc', subject: 's-1', preferred_username: 'ana', name: 'Ana Example', roles, person_id: personId },
  );
  return {
    mode: signal<'open' | 'oidc'>(roles === null ? 'open' : 'oidc'),
    status: signal('ready'),
    user,
    error: signal<string | null>(null),
    canWrite: computed(() => roles === null || roles.some((r) => WRITER_ROLES.includes(r))),
    displayName: computed(() => user()?.name ?? ''),
    signOut: vi.fn(),
    signInAgain: vi.fn(),
  };
}

const STAMP = { row_version: 1, created_at: '2026-12-11T10:00:00Z', updated_at: '2026-12-11T10:00:00Z' };

function dashboard(code: string, name: string): DashboardSummary {
  return {
    ...STAMP,
    code,
    name,
    description: `About ${name}`,
    owner_name: 'Cairn',
    mine: false,
    may_change: false,
    visibility: 'everyone',
    organization: null,
    favourite: true,
    widget_count: 1,
    needs_fix: false,
    updated_by: 'x',
  };
}

function search(code: string, name: string): SavedQuery {
  return {
    ...STAMP,
    code,
    name,
    description: `About ${name}`,
    class: null,
    owner_name: 'Cairn',
    mine: false,
    may_change: false,
    visibility: 'everyone',
    organization: null,
    favourite: true,
    needs_fix: false,
    problem: null,
    query: { v: 1 },
    updated_by: 'x',
  } as SavedQuery;
}

class FakeDashboards implements Partial<DashboardsApi> {
  starred: DashboardSummary[] = [];
  overview: DashboardSummary | null = dashboard('overview', 'Overview');
  fail = false;
  favourites(limit = 10): Promise<DashboardList> {
    if (this.fail) {
      return Promise.reject(new ApiError(500, 'x'));
    }
    return Promise.resolve({ total: this.starred.length, limit, offset: 0, items: this.starred });
  }
  get(): Promise<Dashboard> {
    return this.overview ? Promise.resolve(this.overview as unknown as Dashboard) : Promise.reject(new ApiError(404, 'x'));
  }
}

class FakeSearches implements Partial<SavedQueriesApi> {
  starred: SavedQuery[] = [];
  myItems: SavedQuery | null = search('my-items', 'My items');
  list(favourites = false, limit = 200): Promise<SavedQueryList> {
    expect(favourites).toBe(true);
    return Promise.resolve({ total: this.starred.length, limit, offset: 0, items: this.starred });
  }
  get(): Promise<SavedQuery> {
    return this.myItems ? Promise.resolve(this.myItems) : Promise.reject(new ApiError(404, 'x'));
  }
}

class FakeQuality implements Partial<QualityApi> {
  answer: QualitySummary | ApiError = {
    checked: 30,
    errors: 6,
    day: '2026-12-11',
    last_run: null,
    rules: [],
    trend: [],
    organizations: [
      { id: 'o-1', name: 'Retail Banking', checked: 20, errors: 5, percent: 25 },
      { id: 'o-2', name: null, checked: 10, errors: 1, percent: 10 },
    ],
  };
  asked: [string | null, number][] = [];
  summary(organization: string | null, days: number): Promise<QualitySummary> {
    this.asked.push([organization, days]);
    return this.answer instanceof ApiError ? Promise.reject(this.answer) : Promise.resolve(this.answer);
  }
}

interface Fakes {
  dashboards: FakeDashboards;
  searches: FakeSearches;
  quality: FakeQuality;
}

function fakes(): Fakes {
  return { dashboards: new FakeDashboards(), searches: new FakeSearches(), quality: new FakeQuality() };
}

async function openHome(roles: string[] | null, f: Fakes = fakes(), personId: string | null = 'p-1') {
  TestBed.configureTestingModule({
    providers: [
      ...providers(new FakeApi()),
      { provide: Auth, useValue: fakeAuth(roles, personId) },
      { provide: DashboardsApi, useValue: f.dashboards },
      { provide: SavedQueriesApi, useValue: f.searches },
      { provide: QualityApi, useValue: f.quality },
    ],
  });
  const harness = await RouterTestingHarness.create('/home');
  await settled(harness.fixture);
  await new Promise((done) => setTimeout(done));
  await settled(harness.fixture);
  return harness.routeNativeElement as HTMLElement;
}

function text(el: Element | null): string {
  return (el?.textContent ?? '').replace(/\s+/g, ' ').trim();
}

function headings(el: HTMLElement): string[] {
  return Array.from(el.querySelectorAll('h2')).map((h) => text(h));
}

describe('the blocks of Home per profile', () => {
  it('gives each profile the blocks of section 5.1 that step U5 owns', () => {
    expect(HOME_BLOCKS.reader).toEqual(['dashboards', 'quality', 'searches']);
    expect(HOME_BLOCKS.editor).toContain('searches');
    expect(HOME_BLOCKS['data-care']).toContain('quality');
    expect(HOME_BLOCKS.everything).toEqual(HOME_BLOCKS.reader);
    for (const profile of Object.keys(HOME_BLOCKS) as Profile[]) {
      expect(HOME_BLOCKS[profile].length, profile).toBeGreaterThan(0);
    }
  });

  it('gives a person with several profiles each block once, in the order of the first profile', () => {
    expect(homeBlocks(['security', 'reader'])).toEqual(['dashboards', 'searches', 'quality']);
    expect(homeBlocks(['editor', 'editor'])).toEqual(['searches', 'dashboards']);
  });

  it('is a route of its own, loaded on first use, with its own link outside the work links', async () => {
    const { routes } = await import('./app.routes');
    const home = routes.find((r) => r.path === 'home');
    expect(home?.loadComponent).toBeDefined();
    expect(home?.component).toBeUndefined();
    expect(NOT_IN_NAV).toContain('home');
  });
});

describe('the Home page', () => {
  it('shows the blocks of a reader in their order: dashboards, data quality, searches', async () => {
    const f = fakes();
    f.dashboards.starred = [dashboard('ops', 'Operations')];
    f.searches.starred = [search('linux', 'Linux servers')];
    const el = await openHome(['it-manager'], f);
    expect(text(el.querySelector('h1'))).toBe('Home');
    expect(headings(el)).toEqual(['Starred dashboards', 'Data quality by organization', 'Starred searches']);
    expect(el.querySelector('a[href="/dashboards/ops"]')?.textContent).toBe('Operations');
    expect(el.querySelector('a[href="/saved-searches/linux"]')?.textContent).toBe('Linux servers');
    // "My items" first, then the starred searches.
    const searches = Array.from(el.querySelectorAll('ul[aria-labelledby=home-searches] a')).map((a) => text(a));
    expect(searches).toEqual(['My items', 'Linux servers']);
    expect(text(el)).toContain('All saved searches');
    expect(text(el)).toContain('All dashboards');
  });

  it('shows data quality by organization, each organization a link, and the full page', async () => {
    const f = fakes();
    const el = await openHome(['it-manager'], f);
    expect(f.quality.asked).toEqual([[null, 0]]);
    const rows = Array.from(el.querySelectorAll('#home-quality tbody tr')).map((r) => Array.from(r.children).map((c) => text(c)));
    expect(rows).toEqual([
      ['Retail Banking', '20', '5', '25 %'],
      ['An organization you cannot see', '10', '1', '10 %'],
    ]);
    const org = el.querySelector('#home-quality a') as HTMLAnchorElement;
    expect(org.getAttribute('href')).toBe('/quality?organization=o-1');
    expect(el.querySelector('a[href="/quality"]')?.textContent).toBe('All of data quality');
  });

  it('keeps at most 5 organizations', async () => {
    const f = fakes();
    const s = f.quality.answer as QualitySummary;
    s.organizations = Array.from({ length: 8 }, (_, i) => ({ id: `o-${i}`, name: `Org ${i}`, checked: 10, errors: 8 - i, percent: 80 - 10 * i }));
    const el = await openHome(['it-manager'], f);
    expect(el.querySelectorAll('#home-quality tbody tr').length).toBe(5);
  });

  it('says the next step when nothing is starred, and shows "Overview" in place of starred dashboards', async () => {
    const f = fakes();
    const el = await openHome(['it-manager'], f);
    expect(text(el)).toContain('No dashboard is starred yet. Star a dashboard on its page to see it here.');
    expect(el.querySelector('a[href="/dashboards/overview"]')?.textContent).toBe('Overview');
    expect(text(el)).toContain('Open the dashboards');
    expect(text(el)).toContain('No saved search is starred yet. Star a search on its page to see it here.');
    expect(text(el)).toContain('Open the saved searches');
    // Each empty state has one action only.
    for (const empty of Array.from(el.querySelectorAll('.c-empty'))) {
      expect(empty.querySelectorAll('a, button').length).toBe(1);
    }
  });

  it('says so when Overview is gone and no search is there at all', async () => {
    const f = fakes();
    f.dashboards.overview = null;
    f.searches.myItems = null;
    const el = await openHome(['it-manager'], f);
    expect(el.querySelector('ul[aria-labelledby=home-dashboards]')).toBeNull();
    expect(el.querySelector('ul[aria-labelledby=home-searches]')).toBeNull();
    expect(text(el)).toContain('No dashboard is starred yet.');
    expect(text(el)).toContain('No saved search is starred yet.');
  });

  it('says when data quality was never checked, or found nothing the person can see', async () => {
    const f = fakes();
    f.quality.answer = { checked: 0, errors: 0, day: null, last_run: null, rules: [], trend: [], organizations: [] };
    let el = await openHome(['it-manager'], f);
    expect(text(el)).toContain('No data quality check has run yet.');
    expect(el.querySelector('#home-quality')).toBeNull();
    TestBed.resetTestingModule();
    const g = fakes();
    g.quality.answer = { checked: 0, errors: 0, day: '2026-12-11', last_run: null, rules: [], trend: [], organizations: [] };
    el = await openHome(['it-manager'], g);
    expect(text(el)).toContain('No item you can see was checked at the last run.');
  });

  it('says why "My items" finds nothing when the sign-in is linked to no person', async () => {
    const el = await openHome(['product-owner'], fakes(), null);
    expect(text(el.querySelector('#home-no-person'))).toBe(
      'It finds nothing for you yet: your sign-in is not linked to a person in Cairn. Ask a Cairn administrator to add your sign-in to your person.',
    );
    TestBed.resetTestingModule();
    const linked = await openHome(['product-owner'], fakes(), 'p-1');
    expect(linked.querySelector('#home-no-person')).toBeNull();
    expect(text(linked)).toContain('About My items');
  });

  it('shows the error of one block and still the others', async () => {
    const f = fakes();
    f.dashboards.fail = true;
    f.quality.answer = new ApiError(503, 'x');
    const el = await openHome(['it-manager'], f);
    const alerts = Array.from(el.querySelectorAll('[role=alert]')).map((a) => text(a));
    expect(alerts).toEqual([
      'The starred dashboards could not be loaded: the server answered with an error (500).',
      'Data quality could not be loaded: the server answered with an error (503).',
    ]);
    expect(text(el)).toContain('My items');
  });

  it('gives an editor the searches first, and no data quality block (U7 adds the Editor blocks)', async () => {
    const el = await openHome(['product-owner']);
    expect(headings(el)).toEqual(['Starred searches', 'Starred dashboards']);
  });

  it('gives security, data care and an administrator their blocks', async () => {
    expect(headings(await openHome(['rssi']))).toEqual(['Starred dashboards', 'Starred searches']);
    TestBed.resetTestingModule();
    expect(headings(await openHome(['importer']))).toEqual(['Data quality by organization', 'Starred searches', 'Starred dashboards']);
    TestBed.resetTestingModule();
    expect(headings(await openHome(['admin']))).toEqual(['Data quality by organization', 'Starred searches', 'Starred dashboards']);
  });

  it('opens with sign-in off too, with the blocks of a reader and no "My items" (nobody signed in)', async () => {
    const el = await openHome(null, fakes(), null);
    expect(headings(el)).toEqual(['Starred dashboards', 'Data quality by organization', 'Starred searches']);
    expect(el.querySelector('#home-no-person')).toBeNull();
    expect(el.querySelector('a[href="/saved-searches/my-items"]')).toBeNull();
  });
});

describe('the link "Home"', () => {
  async function shell(roles: string[] | null, url: string) {
    TestBed.resetTestingModule();
    const f = fakes();
    TestBed.configureTestingModule({
      providers: [
        ...providers(new FakeApi()),
        { provide: Auth, useValue: fakeAuth(roles) },
        { provide: DashboardsApi, useValue: f.dashboards },
        { provide: SavedQueriesApi, useValue: f.searches },
        { provide: QualityApi, useValue: f.quality },
      ],
    });
    const fixture = TestBed.createComponent(App);
    await TestBed.inject(Router).navigateByUrl(url);
    await settled(fixture);
    const nav = (fixture.nativeElement as HTMLElement).querySelector('nav[aria-label=Main]') as HTMLElement;
    return nav;
  }

  it('is the first link of the work navigation of a person who signed in, current on Home', async () => {
    let nav = await shell(['it-manager'], '/home');
    const home = nav.querySelector('.c-sidenav__body a') as HTMLAnchorElement;
    expect(text(home)).toBe('Home');
    expect(home.getAttribute('href')).toBe('/home');
    expect(home.getAttribute('aria-current')).toBe('page');
    expect(nav.querySelectorAll('[aria-current]').length).toBe(1);
    // Not one of the links of the profile: the work links keep their class and count.
    expect(home.classList.contains('c-nav__link')).toBe(false);
    nav = await shell(['it-manager'], '/nothing/here');
    expect(nav.querySelector('a.c-nav__home')?.getAttribute('aria-current')).toBeNull();
  });

  it('is not there with sign-in off, nor in the Administration area', async () => {
    let nav = await shell(null, '/');
    expect(nav.querySelector('a.c-nav__home')).toBeNull();
    nav = await shell(['admin'], '/administration');
    expect(nav.querySelector('a.c-nav__home')).toBeNull();
  });
});

describe('`me` in a contact test', () => {
  it('is kept from a stored query and back, never with members', () => {
    const query = { v: 1, where: { or: [{ contact: 'owner', party: ME }, { contact: 'support_team', party: ME, members: true }] } };
    const state = fromQuery(query as never);
    const back = toQuery(state) as { where: { or: unknown[] } };
    expect(back.where.or).toEqual([
      { contact: 'owner', party: 'me' },
      { contact: 'support_team', party: 'me' },
    ]);
    expect(ME_WORDS).toBe('you or one of your teams');
  });
});
