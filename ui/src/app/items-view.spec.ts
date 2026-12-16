import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { Me, SavedQuery, SavedQueryList, SearchPage, SearchQuery } from './api';
import { ApiError } from './api.service';
import { Auth, WRITER_ROLES } from './auth';
import { CiList } from './ci-list';
import { MY_ITEMS_QUERY } from './home-blocks';
import { defaultView, namesNoList, viewOf } from './items-view';
import { VIEW_QUERIES, rowOf, withFilters } from './items-view-run';
import { SavedQueriesApi } from './saved-queries-api';
import { SearchApi } from './search-api';
import { FakeApi, providers, settled } from './testing';

// UX plan step U9: the views of the item list, the default view of each profile, "More" and the folded "Search in".

const NO_FILTERS = { q: '', everywhere: false, cls: '', organization: '', withSubs: true, criticality: '', eolStatus: '', productModel: '', showRetired: false };

function fakeAuth(roles: string[]) {
  const user = signal<Me | null>({ auth_mode: 'oidc', subject: 's-1', preferred_username: 'pia', name: 'Pia Example', roles });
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

function saved(code: string, name: string, extra: Partial<SavedQuery> = {}): SavedQuery {
  return { code, name, favourite: false, mine: true, query: { v: 1, class: 'server' }, ...extra } as SavedQuery;
}

interface Setup {
  roles?: string[];
  savedList?: SavedQuery[];
  get?: SavedQuery | ApiError;
  found?: SearchPage;
}

async function open(url: string, setup: Setup = {}) {
  localStorage.clear();
  const api = new FakeApi();
  const searches: SearchQuery[] = [];
  const list: SavedQueryList = { items: setup.savedList ?? [], total: (setup.savedList ?? []).length } as SavedQueryList;
  TestBed.configureTestingModule({
    providers: [
      ...providers(api),
      ...(setup.roles ? [{ provide: Auth, useValue: fakeAuth(setup.roles) }] : []),
      {
        provide: SavedQueriesApi,
        useValue: {
          list: () => Promise.resolve(list),
          get: () => (setup.get instanceof ApiError ? Promise.reject(setup.get) : Promise.resolve(setup.get ?? saved('x', 'x'))),
        },
      },
      {
        provide: SearchApi,
        useValue: {
          search: (query: SearchQuery) => {
            searches.push(query);
            return Promise.resolve(setup.found ?? { columns: [], items: [], limit: 50, offset: 0, total: 0 });
          },
        },
      },
    ],
  });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl(url, CiList);
  await settled(harness.fixture);
  await settled(harness.fixture);
  return { harness, api, searches, el: harness.routeNativeElement as HTMLElement };
}

const text = (el: Element | null | undefined) => (el?.textContent ?? '').replace(/\s+/g, ' ').trim();
const menuItems = (el: HTMLElement, label: string) =>
  Array.from(el.querySelectorAll(`.c-menu[aria-label="${label}"] [role=menuitem]`)).map((a) => text(a));

describe('the views of the item list: names and defaults', () => {
  it('gives each profile its default view', () => {
    expect(defaultView(['editor'])).toBe('mine');
    expect(defaultView(['data-care'])).toBe('changed');
    expect(defaultView(['security'])).toBe('all');
    expect(defaultView(['reader'])).toBe('all');
    expect(defaultView(['administrator'])).toBe('all');
    expect(defaultView(['everything'])).toBe('all');
    expect(defaultView(['reader', 'editor'])).toBe('mine');
  });

  it('applies the default only to an address that names no list', () => {
    expect(namesNoList([])).toBe(true);
    expect(namesNoList(['utm'])).toBe(true);
    for (const key of ['view', 'q', 'in', 'class', 'organization', 'criticality', 'eol_status', 'product_model', 'retired', 'offset']) {
      expect(namesNoList([key])).toBe(false);
    }
  });

  it('reads a view of the address; "all" and an unknown value are "All items"', () => {
    expect(viewOf('mine')).toBe('mine');
    expect(viewOf('changed')).toBe('changed');
    expect(viewOf('saved:linux-servers')).toBe('saved:linux-servers');
    expect(viewOf('all')).toBeNull();
    expect(viewOf('saved:')).toBeNull();
    expect(viewOf('nothing')).toBeNull();
    expect(viewOf(null)).toBeNull();
  });
});

describe('the views of the item list: queries', () => {
  it('"My items" is the query of Home; "Changed this week" the last 7 days', () => {
    expect(VIEW_QUERIES.mine).toBe(MY_ITEMS_QUERY);
    expect(VIEW_QUERIES.changed.where).toEqual({ not: { field: 'updated_at', op: 'older_than', value: 'P7D' } });
  });

  it('keeps a view as it is without filters, with the columns of the list', () => {
    const q = withFilters(MY_ITEMS_QUERY, NO_FILTERS);
    expect(q.where).toEqual(MY_ITEMS_QUERY.where);
    expect(q.sort).toEqual(MY_ITEMS_QUERY.sort);
    expect(q.columns).toContain('updated_at');
    expect(q.include_obsolete).toBe(false);
  });

  it('adds each filter of the list as one more condition', () => {
    const q = withFilters(
      { v: 1, class: 'server', where: { field: 'criticality', op: 'eq', value: 'high' } },
      { q: 'web', everywhere: false, cls: 'host', organization: 'o-1', withSubs: true, criticality: 'low', eolStatus: 'ended', productModel: 'm-1', showRetired: true },
    );
    expect(q.class).toBe('server');
    expect(q.include_obsolete).toBe(true);
    expect(q.where).toEqual({
      and: [
        { field: 'criticality', op: 'eq', value: 'high' },
        { field: 'name', op: 'contains', value: 'web' },
        { field: 'class', op: 'eq', value: 'host' },
        { field: 'organization', op: 'eq', value: 'o-1', subtree: true },
        { field: 'criticality', op: 'eq', value: 'low' },
        { field: 'eol_status', op: 'eq', value: 'ended' },
        { or: [{ field: 'product_model', op: 'eq', value: 'm-1' }, { field: 'os_model', op: 'eq', value: 'm-1' }] },
      ],
    });
  });

  it('searches the words everywhere with the text of the query, and takes the class when the view has none', () => {
    const q = withFilters({ v: 1, text: 'linux' }, { ...NO_FILTERS, q: 'par', everywhere: true, cls: 'server', organization: 'o-1', withSubs: false });
    expect(q.text).toBe('linux par');
    expect(q.class).toBe('server');
    expect(q.where).toEqual({ field: 'organization', op: 'eq', value: 'o-1' });
  });

  it('reads a row of the engine as a row of the list', () => {
    const row = rowOf('1', { name: 'web01', class: 'server', lifecycle: 'active', criticality: 'high', organization: { id: 'o', name: 'Retail' }, eol_status: 'ended', end_of_support: '2026-01-01', updated_at: '2026-12-02T11:30:00Z' });
    expect(row).toEqual(
      expect.objectContaining({ id: '1', name: 'web01', class: 'server', criticality: 'high', organization_name: 'Retail', eol_status: 'ended', end_of_support: '2026-01-01' }),
    );
    expect(rowOf('2', { name: 'x', organization: null }).organization_name).toBeNull();
  });
});

describe('the views of the item list: the page', () => {
  it('opens "All items" as before with sign-in off, with the views in a picker', async () => {
    const { api, searches, el } = await open('/');
    expect(api.lastQuery).toEqual({ limit: 50, offset: 0 });
    expect(searches).toEqual([]);
    expect(text(el.querySelector('app-items-view-picker .c-menu__trigger'))).toBe('View: All items');
    // No "My items" with sign-in off: nobody is "me".
    expect(menuItems(el, 'View: All items')).toEqual(['All items', 'Changed this week', 'All saved searches…']);
  });

  it('opens the default view of an editor and writes it in the address', async () => {
    const { harness, searches, el } = await open('/', { roles: ['product-owner'] });
    expect(TestBed.inject(Router).url).toBe('/?view=mine');
    expect(searches[0].where).toEqual(MY_ITEMS_QUERY.where);
    expect(text(el.querySelector('app-items-view-picker .c-menu__trigger'))).toBe('View: My items');
    expect(text(el.querySelector('.c-views__note'))).toContain('you or one of your teams');
    expect(harness).toBeTruthy();
  });

  it('opens "Changed this week" for data care, and "All items" for a reader', async () => {
    const care = await open('/', { roles: ['importer'] });
    expect(TestBed.inject(Router).url).toBe('/?view=changed');
    expect(care.searches.length).toBe(1);
    TestBed.resetTestingModule();
    const reader = await open('/', { roles: ['it-manager'] });
    expect(TestBed.inject(Router).url).toBe('/');
    expect(reader.searches).toEqual([]);
  });

  it('keeps an old address as it was: a key of the list gives no default view', async () => {
    const { api, searches } = await open('/?class=server', { roles: ['product-owner'] });
    expect(TestBed.inject(Router).url).toBe('/?class=server');
    expect(api.lastQuery).toEqual({ class: 'server', limit: 50, offset: 0 });
    expect(searches).toEqual([]);
  });

  it('"All items" in the address is the list of before, for an editor too', async () => {
    const { api, searches } = await open('/?view=all', { roles: ['product-owner'] });
    expect(api.lastQuery).toEqual({ limit: 50, offset: 0 });
    expect(searches).toEqual([]);
  });

  it('runs a saved search as a view, narrowed by the filters, and shows its rows in the table', async () => {
    const found: SearchPage = { columns: [], items: [{ id: 'c1', cells: { name: 'db01', class: 'server', lifecycle: 'active', updated_at: '2026-12-02T11:30:00Z' } }], limit: 50, offset: 0, total: 1 };
    const { searches, el } = await open('/?view=saved:linux&q=db', {
      savedList: [saved('linux', 'Linux servers', { favourite: true }), saved('shared', 'Shared one', { mine: false }), saved('own', 'Own unstarred')],
      get: saved('linux', 'Linux servers'),
      found,
    });
    expect(searches[0].class).toBe('server');
    expect(searches[0].where).toEqual({ field: 'name', op: 'contains', value: 'db' });
    expect(text(el.querySelector('tbody tr'))).toContain('db01');
    expect(el.querySelector('tbody a')?.getAttribute('href')).toBe('/cis/c1');
    expect(text(el.querySelector('app-items-view-picker .c-menu__trigger'))).toBe('View: Linux servers');
    // The starred search, then the one shared with the person; their own unstarred search is not offered.
    expect(menuItems(el, 'View: Linux servers')).toEqual(['All items', 'Changed this week', 'Linux servers', 'Shared one', 'All saved searches…']);
    const current = el.querySelector('[role=menuitem][aria-current=true]');
    expect(text(current)).toBe('Linux servers');
    expect(current?.getAttribute('href')).toBe('/?view=saved:linux&q=db');
    expect(el.querySelector('.c-views__note a')?.getAttribute('href')).toBe('/saved-searches/linux');
  });

  it('a view link keeps the filters and goes back to the first page', async () => {
    const { el } = await open('/?q=web&offset=50');
    const changed = Array.from(el.querySelectorAll('app-items-view-picker [role=menuitem]')).find((a) => text(a) === 'Changed this week');
    expect(changed?.getAttribute('href')).toBe('/?q=web&view=changed');
  });

  it('says so when the saved search of the view is gone', async () => {
    const { el } = await open('/?view=saved:gone', { get: new ApiError(404, 'Not found') });
    expect(text(el.querySelector('[role=alert]'))).toContain('This saved search is not found');
  });

  it('puts the other actions in "More", with the names they had', async () => {
    const { el } = await open('/');
    const header = el.querySelector('header.c-page-header') as HTMLElement;
    expect(text(header.querySelector('.c-page-header__actions a'))).toBe('New configuration item');
    expect(text(header.querySelector('app-items-more .c-menu__trigger'))).toBe('More');
    // UX plan step U16: one entry "Import", whose first step asks what the file is.
    expect(menuItems(el, 'More')).toEqual(['Import', 'Deleted items']);
  });

  it('folds "Search in" under "Search options", open when it holds a choice', async () => {
    const plain = await open('/?q=web');
    const details = plain.el.querySelector('#ci-list-in')?.closest('details') as HTMLDetailsElement;
    expect(details.open).toBe(false);
    expect(text(details.querySelector('summary'))).toBe('Search options');
    TestBed.resetTestingModule();
    const set = await open('/?q=web&in=everywhere');
    const open2 = set.el.querySelector('#ci-list-in')?.closest('details') as HTMLDetailsElement;
    expect(open2.open).toBe(true);
    expect(text(open2.querySelector('summary'))).toBe('Search options (1)');
  });

  it('keeps "Search options" open when "Name" is chosen in it, so the focus stays in it', async () => {
    const { harness, el } = await open('/?q=web&in=everywhere');
    const where = el.querySelector('#ci-list-in') as HTMLSelectElement;
    where.value = 'name';
    where.dispatchEvent(new Event('change'));
    await settled(harness.fixture);
    expect(TestBed.inject(Router).url).toBe('/?q=web');
    const details = el.querySelector('#ci-list-in')?.closest('details') as HTMLDetailsElement;
    expect(text(details.querySelector('summary'))).toBe('Search options');
    expect(details.open).toBe(true);
  });

  it('"Clear the search and the filters" keeps "All items" for a person whose default view is another', async () => {
    const editor = await open('/?view=all&q=nothing', { roles: ['product-owner'] });
    const clear = Array.from(editor.el.querySelectorAll('.c-empty a')).find((a) => text(a) === 'Clear the search and the filters');
    expect(clear?.getAttribute('href')).toBe('/?view=all');
    TestBed.resetTestingModule();
    const mine = await open('/?view=mine&q=nothing', { roles: ['product-owner'] });
    const again = Array.from(mine.el.querySelectorAll('.c-empty a')).find((a) => text(a) === 'Clear the search and the filters');
    expect(again?.getAttribute('href')).toBe('/?view=mine');
  });
});
