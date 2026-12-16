import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { Dashboard, DashboardList, DashboardSummary, HomeAttention, HomeChanges, HomeTodo, Me, QualitySummary, RunPage, SavedQuery, SavedQueryList, SearchPage, SearchQuery, Source } from './api';
import { ApiError } from './api.service';
import { App } from './app';
import { Auth, WRITER_ROLES } from './auth';
import { DashboardsApi } from './dashboards-api';
import { FeedsApi } from './feeds-api';
import { HomeApi } from './home-api';
import { HOME_BLOCKS, MY_ITEMS_QUERY, homeBlocks } from './home-blocks';
import { NOT_IN_NAV } from './nav-items';
import { Profile } from './profile';
import { QualityApi } from './quality-api';
import { SavedQueriesApi } from './saved-queries-api';
import { SearchApi } from './search-api';
import { ME, ME_WORDS, fromAddress, fromQuery, toQuery } from './search-query';
import { FakeApi, providers, settled } from './testing';
import { VulnerabilitiesApi } from './vulnerabilities-api';

// UX plan steps U4 and U5: Home, its blocks per profile and their empty states; the link "Home"; `me` in a search.

function fakeAuth(roles: string[] | null) {
  const user = signal<Me | null>(
    roles === null ? null : { auth_mode: 'oidc', subject: 's-1', preferred_username: 'ana', name: 'Ana Example', roles },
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
  list(favourites = false, limit = 200): Promise<SavedQueryList> {
    // Changed for UX plan step U9: the view picker of the item list (a page these tests open too) reads all the
    // searches of the person; Home still reads only the starred ones.
    if (!favourites) {
      return Promise.resolve({ total: 0, limit, offset: 0, items: [] });
    }
    return Promise.resolve({ total: this.starred.length, limit, offset: 0, items: this.starred });
  }
}

/** The search API of the block "My items": the items it gives, and the queries it was asked. */
class FakeSearch implements Partial<SearchApi> {
  mine: { id: string; name: string }[] = [{ id: 'ci-1', name: 'billing-app' }];
  total: number | null = null;
  fail = false;
  asked: [SearchQuery, number, number][] = [];
  search(query: SearchQuery, limit: number, offset: number): Promise<SearchPage> {
    this.asked.push([query, limit, offset]);
    if (this.fail) {
      return Promise.reject(new ApiError(500, 'x'));
    }
    const items = this.mine.map((m) => ({ id: m.id, cells: { name: m.name } }));
    return Promise.resolve({ columns: ['name'], items, limit, offset, total: this.total ?? items.length });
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

/** `GET /me/person` of the block "My items": the person it gives, and how many times it was asked. */
class FakeHome implements Partial<HomeApi> {
  person: string | null | ApiError = 'p-1';
  asked = 0;
  myPerson(): Promise<string | null> {
    this.asked++;
    return this.person instanceof ApiError ? Promise.reject(this.person) : Promise.resolve(this.person);
  }
  // The Editor blocks (step U7, home-editor.spec.ts), with nothing to show.
  attention(limit: number): Promise<HomeAttention> {
    return Promise.resolve({ person: true, items: 0, vulnerable: 0, ended: 0, data_errors: 0, total: 0, limit, rows: [] });
  }
  changes(limit: number): Promise<HomeChanges> {
    return Promise.resolve({ person: true, limit, items: [] });
  }
  // The Data care blocks (step U15, todo.spec.ts), with nothing to show.
  todo(): Promise<HomeTodo> {
    return Promise.resolve({ runs: { waiting: 0, held: 0, failed: 0 }, bound: 1000, to_review: 0, to_link: 0, duplicates: 0, quality: { day: null, errors: 0, rules: 0, worst: null } });
  }
  runsToDo(limit: number): Promise<RunPage> {
    return Promise.resolve({ limit, offset: 0, more: false, items: [] });
  }
  sources(): Promise<Source[]> {
    return Promise.resolve([]);
  }
}

interface Fakes {
  home: FakeHome;
  dashboards: FakeDashboards;
  searches: FakeSearches;
  quality: FakeQuality;
  search: FakeSearch;
}

function fakes(): Fakes {
  return { home: new FakeHome(), dashboards: new FakeDashboards(), searches: new FakeSearches(), quality: new FakeQuality(), search: new FakeSearch() };
}

/** The headings of the blocks of an editor: the Editor blocks of step U7 first. */
const EDITOR_HEADINGS = ['Needs your action', 'Recent changes to your items', 'My items', 'Starred searches', 'Starred dashboards'];

const NO_VULNERABILITY = {
  ranked: () => Promise.resolve({ total: 0, items_exposed: 0, limit: 1, offset: 0, decision: 'open', reach_computed_at: null, feeds: [], items: [] }),
  trend: () => Promise.resolve({ days: [], first_day: null, last_day: null }),
};

async function openHome(roles: string[] | null, f: Fakes = fakes()) {
  TestBed.configureTestingModule({
    providers: [
      ...providers(new FakeApi()),
      { provide: Auth, useValue: fakeAuth(roles) },
      { provide: HomeApi, useValue: f.home },
      { provide: DashboardsApi, useValue: f.dashboards },
      { provide: SavedQueriesApi, useValue: f.searches },
      { provide: QualityApi, useValue: f.quality },
      { provide: SearchApi, useValue: f.search },
      // The Security blocks (step U6), with nothing to show.
      { provide: FeedsApi, useValue: { feeds: () => Promise.resolve([]) } },
      { provide: VulnerabilitiesApi, useValue: NO_VULNERABILITY },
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
    expect(HOME_BLOCKS.reader).toEqual(['dashboards', 'mine', 'quality', 'searches']);
    expect(HOME_BLOCKS.editor).toEqual(['attention', 'changes', 'mine', 'searches', 'dashboards']);
    expect(HOME_BLOCKS['data-care']).toContain('quality');
    // Sign-in off: the blocks of a reader but "My items" (nobody is "me").
    expect(HOME_BLOCKS.everything).toEqual(HOME_BLOCKS.reader.filter((b) => b !== 'mine'));
    for (const profile of Object.keys(HOME_BLOCKS) as Profile[]) {
      expect(HOME_BLOCKS[profile].length, profile).toBeGreaterThan(0);
      expect(HOME_BLOCKS[profile].includes('mine'), profile).toBe(profile !== 'everything');
      expect(HOME_BLOCKS[profile].includes('attention'), profile).toBe(profile === 'editor');
    }
  });

  it('gives a person with several profiles each block once, in the order of the first profile', () => {
    expect(homeBlocks(['security', 'reader'])).toEqual(['feeds', 'exposure', 'services', 'trend', 'dashboards', 'mine', 'searches', 'quality']);
    expect(homeBlocks(['editor', 'editor'])).toEqual(['attention', 'changes', 'mine', 'searches', 'dashboards']);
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
  it('shows the blocks of a reader in their order: dashboards, my items, data quality, searches', async () => {
    const f = fakes();
    f.dashboards.starred = [dashboard('ops', 'Operations')];
    f.searches.starred = [search('linux', 'Linux servers')];
    const el = await openHome(['it-manager'], f);
    expect(text(el.querySelector('h1'))).toBe('Home');
    expect(headings(el)).toEqual(['Starred dashboards', 'My items', 'Data quality by organization', 'Starred searches']);
    expect(el.querySelector('a[href="/dashboards/ops"]')?.textContent).toBe('Operations');
    expect(el.querySelector('a[href="/saved-searches/linux"]')?.textContent).toBe('Linux servers');
    // No saved search "My items": only the starred searches.
    const searches = Array.from(el.querySelectorAll('ul[aria-labelledby=home-searches] a')).map((a) => text(a));
    expect(searches).toEqual(['Linux servers']);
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

  it('runs the "me" search of "My items" and shows the items, their number and the link to the search', async () => {
    const f = fakes();
    f.search.mine = [
      { id: 'ci-1', name: 'billing-app' },
      { id: 'ci-2', name: '' },
    ];
    f.search.total = 14;
    const el = await openHome(['product-owner'], f);
    // One request: the search of the block, with the name only, the first 10.
    expect(f.search.asked).toEqual([[{ ...MY_ITEMS_QUERY, columns: ['name'] }, 10, 0]]);
    const where = MY_ITEMS_QUERY.where as { or: { contact: string; party: string }[] };
    expect(where.or.map((c) => [c.contact, c.party])).toEqual([
      ['owner', 'me'],
      ['business_owner', 'me'],
      ['technical_owner', 'me'],
      ['support_team', 'me'],
    ]);
    const section = el.querySelector('#home-mine-section') as HTMLElement;
    expect(text(section)).toContain('14 items where you or one of your teams is owner, business owner, technical owner or support team.');
    const links = Array.from(section.querySelectorAll('ul[aria-labelledby=home-mine] a')).map((a) => [text(a), a.getAttribute('href')]);
    expect(links).toEqual([
      ['billing-app', '/cis/ci-1'],
      ['An item with no name', '/cis/ci-2'],
    ]);
    const all = Array.from(section.querySelectorAll('a')).find((a) => text(a) === 'All my items in the search') as HTMLAnchorElement;
    const url = new URL(all.href, 'http://x');
    expect(url.pathname).toBe('/search');
    expect(fromAddress(url.searchParams.get('query'))).toEqual(MY_ITEMS_QUERY);
  });

  it('says the next step when "My items" finds nothing, and shows its error alone', async () => {
    const f = fakes();
    f.search.mine = [];
    let el = await openHome(['product-owner'], f);
    const section = el.querySelector('#home-mine-section') as HTMLElement;
    expect(text(section)).toContain('No item has you or one of your teams as owner, business owner, technical owner or support team.');
    expect(section.querySelector('.c-empty a')?.getAttribute('href')).toBe('/');
    TestBed.resetTestingModule();
    const g = fakes();
    g.search.fail = true;
    el = await openHome(['product-owner'], g);
    expect(text(el.querySelector('#home-mine-section [role=alert]'))).toBe(
      'Your items could not be loaded: the server answered with an error (500).',
    );
    expect(headings(el)).toEqual(EDITOR_HEADINGS);
  });

  it('says why "My items" finds nothing when the sign-in is linked to no person, and asks nothing', async () => {
    const f = fakes();
    f.home.person = null;
    const el = await openHome(['product-owner'], f);
    expect(text(el.querySelector('#home-no-person'))).toBe(
      'Your sign-in is not linked to a person in Cairn, so no item is yours yet. Ask a Cairn administrator to add your sign-in to your person.',
    );
    expect(f.home.asked).toBe(1);
    expect(f.search.asked).toEqual([]);
    TestBed.resetTestingModule();
    const g = fakes();
    const linked = await openHome(['product-owner'], g);
    expect(linked.querySelector('#home-no-person')).toBeNull();
    expect(text(linked)).toContain('billing-app');
    expect(g.home.asked).toBe(1);
  });

  it('shows the error of GET /me/person in "My items" alone, and runs no search', async () => {
    const f = fakes();
    f.home.person = new ApiError(503, 'x');
    const el = await openHome(['product-owner'], f);
    expect(text(el.querySelector('#home-mine-section [role=alert]'))).toBe(
      'Your items could not be loaded: the server answered with an error (503).',
    );
    expect(el.querySelector('#home-no-person')).toBeNull();
    expect(f.search.asked).toEqual([]);
    expect(headings(el)).toEqual(EDITOR_HEADINGS);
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
    expect(text(el)).toContain('billing-app');
  });

  it('gives an editor the Editor blocks first (step U7), then the searches, and no data quality block', async () => {
    const el = await openHome(['product-owner']);
    expect(headings(el)).toEqual(EDITOR_HEADINGS);
  });

  it('gives security, data care and an administrator their blocks', async () => {
    // The Security blocks of step U6 come first (home-security.spec.ts).
    expect(headings(await openHome(['rssi']))).toEqual(['Vulnerabilities', 'Business services at risk', 'Open exposures over time', 'Starred dashboards', 'My items', 'Starred searches']);
    TestBed.resetTestingModule();
    // The Data care blocks of step U15 come first (todo.spec.ts); an administrator also gets "Platform".
    const dataCare = ['To do', 'Runs that need you', 'Sources with no recent successful run'];
    expect(headings(await openHome(['importer']))).toEqual([...dataCare, 'Data quality by organization', 'My items', 'Starred searches', 'Starred dashboards']);
    TestBed.resetTestingModule();
    expect(headings(await openHome(['admin']))).toEqual([...dataCare, 'Platform', 'Data quality by organization', 'My items', 'Starred searches', 'Starred dashboards']);
  });

  it('opens with sign-in off too, with the blocks of a reader and no "My items" (nobody signed in)', async () => {
    const f = fakes();
    const el = await openHome(null, f);
    expect(headings(el)).toEqual(['Starred dashboards', 'Data quality by organization', 'Starred searches']);
    expect(el.querySelector('#home-no-person')).toBeNull();
    expect(f.home.asked).toBe(0);
    expect(f.search.asked).toEqual([]);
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
        { provide: HomeApi, useValue: f.home },
        { provide: DashboardsApi, useValue: f.dashboards },
        { provide: SavedQueriesApi, useValue: f.searches },
        { provide: QualityApi, useValue: f.quality },
        { provide: SearchApi, useValue: f.search },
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
