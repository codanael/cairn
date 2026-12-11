import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { FilterField, Metamodel, MyOrganizations, QueryCheck, SavedQuery, SavedQueryIn, SavedQueryList, SavedQueryPatch, SearchPage, SearchQuery } from './api';
import { ApiError, Change } from './api.service';
import { MySearches } from './my-searches';
import { SavedQueriesApi } from './saved-queries-api';
import { SearchApi } from './search-api';
import { toAddress } from './search-query';
import { FakeApi, providers, settled } from './testing';

const QUERY: SearchQuery = { v: 1, class: 'server', text: 'db' };

class FakeSearch implements Partial<SearchApi> {
  search(): Promise<SearchPage> {
    return Promise.resolve({ total: 0, limit: 50, offset: 0, columns: ['name'], items: [] });
  }
  check(): Promise<QueryCheck> {
    return Promise.resolve({ valid: true, errors: [] });
  }
  fields(): Promise<FilterField[]> {
    return Promise.resolve([]);
  }
  metamodel(): Promise<Metamodel> {
    return Promise.resolve({ version: 1, classes: [], rel_types: [], rel_rules: [] });
  }
}

class FakeSaved implements Partial<SavedQueriesApi> {
  saves: [SavedQueryIn, Change][] = [];
  updates: [string, SavedQueryPatch][] = [];
  error: ApiError | null = null;
  favourites: SavedQuery[] = [];
  save(body: SavedQueryIn, change: Change): Promise<SavedQuery> {
    this.saves.push([body, change]);
    if (this.error) {
      return Promise.reject(this.error);
    }
    return Promise.resolve({ code: 'db-servers', name: body.name } as SavedQuery);
  }
  update(code: string, body: SavedQueryPatch): Promise<SavedQuery> {
    this.updates.push([code, body]);
    if (this.error) {
      return Promise.reject(this.error);
    }
    return Promise.resolve({ code, name: 'DB servers' } as SavedQuery);
  }
  list(): Promise<SavedQueryList> {
    return Promise.resolve({ total: this.favourites.length + 1, limit: 10, offset: 0, items: this.favourites });
  }
}

class Api extends FakeApi {
  myOrganizations(): Promise<MyOrganizations> {
    return Promise.resolve({ all: true, checked: false, default_organization_id: null, organizations: [{ id: 'o-1', name: 'Group', level: 'write', granted: true, shared_read: false }] });
  }
  organizationTree() {
    return Promise.resolve([]);
  }
}

async function open(saved: FakeSaved, more = '') {
  TestBed.configureTestingModule({
    providers: [...providers(new Api()), { provide: SearchApi, useValue: new FakeSearch() }, { provide: SavedQueriesApi, useValue: saved }],
  });
  const harness = await RouterTestingHarness.create(`/search?query=${encodeURIComponent(toAddress(QUERY))}${more}`);
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

function button(el: HTMLElement, text: string): HTMLButtonElement {
  const found = [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === text);
  if (!found) {
    throw new Error(`no button ${text}`);
  }
  return found;
}

function type(input: HTMLInputElement | HTMLTextAreaElement, value: string): void {
  input.value = value;
  input.dispatchEvent(new Event('input'));
}

describe('"Save this search" on the search screen', () => {
  it('saves the search that ran, with its name and who sees it, then links to it', async () => {
    const saved = new FakeSaved();
    const { el, harness } = await open(saved);
    expect(el.querySelector('#s-save')).toBeNull();
    const toggle = button(el, 'Save this search');
    toggle.click();
    await settled(harness.fixture);
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    const form = el.querySelector('#s-save') as HTMLFormElement;
    type(form.querySelector('input') as HTMLInputElement, '  DB servers ');
    type(form.querySelector('textarea') as HTMLTextAreaElement, 'For the DBA');
    // Open mode: every choice is offered.
    expect(form.querySelector('input[value="everyone"]')).not.toBeNull();
    (form.querySelector('input[value="organization"]') as HTMLInputElement).click();
    await settled(harness.fixture);
    button(form, 'Save').click();
    await settled(harness.fixture);
    expect(saved.saves[0][0]).toEqual({ name: 'DB servers', description: 'For the DBA', query: QUERY, visibility: 'organization', organization_id: 'o-1' });
    const link = el.querySelector('[role="status"] a') as HTMLAnchorElement;
    expect(link.textContent).toBe('DB servers');
    expect(link.getAttribute('href')).toContain('/saved-searches/db-servers');
  });

  it('asks for a name and shows a refusal of the server in words', async () => {
    const saved = new FakeSaved();
    const { el, harness } = await open(saved);
    button(el, 'Save this search').click();
    await settled(harness.fixture);
    button(el, 'Save').click();
    await settled(harness.fixture);
    expect(el.querySelector('#s-save [role="alert"]')?.textContent).toBe('Give the search a name.');
    expect(saved.saves).toEqual([]);
    saved.error = new ApiError(403, 'only an administrator shares a search with everyone');
    type(el.querySelector('#s-save input') as HTMLInputElement, 'All');
    button(el, 'Save').click();
    await settled(harness.fixture);
    expect(el.querySelector('#s-save [role="alert"]')?.textContent).toBe('Only an administrator shares a search with everyone.');
  });
});

describe('"Edit the filter" of a saved search, back on the search screen', () => {
  it('saves the filter that ran into the saved search of the address, which keeps its code', async () => {
    const saved = new FakeSaved();
    const { el, harness } = await open(saved, '&saved=db-servers');
    button(el, 'Save the filter into the saved search').click();
    await settled(harness.fixture);
    expect(saved.updates).toEqual([['db-servers', { query: QUERY }]]);
    expect(saved.saves).toEqual([]);
    const link = el.querySelector('[role="status"] a') as HTMLAnchorElement;
    expect(link.getAttribute('href')).toContain('/saved-searches/db-servers');
    saved.error = new ApiError(403, 'only the owner or an administrator changes a saved search');
    button(el, 'Save the filter into the saved search').click();
    await settled(harness.fixture);
    expect(el.querySelector('[role="alert"]')?.textContent).toBe('Only the owner or an administrator changes a saved search.');
  });

  it('keeps the saved search in the address when the filter runs again', async () => {
    const saved = new FakeSaved();
    const { harness } = await open(saved, '&saved=db-servers');
    const el = harness.routeNativeElement as HTMLElement;
    type(el.querySelector('#s-text') as HTMLInputElement, 'web');
    (el.querySelector('form[role="search"] button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    const url = decodeURIComponent(TestBed.inject(Router).url);
    expect(url).toContain('"text":"web"');
    expect(url).toContain('saved=db-servers');
  });

  it('offers no update without a saved search in the address', async () => {
    const { el } = await open(new FakeSaved());
    expect([...el.querySelectorAll('button')].some((b) => b.textContent?.includes('into the saved search'))).toBe(false);
  });
});

describe('"My searches" under the search box of the item list', () => {
  it('lists the starred searches as links, and a link to all of them when there are more', async () => {
    const saved = new FakeSaved();
    saved.favourites = [{ code: 'linux', name: 'Linux servers' } as SavedQuery];
    TestBed.configureTestingModule({ providers: [...providers(new Api()), { provide: SavedQueriesApi, useValue: saved }] });
    const fixture = TestBed.createComponent(MySearches);
    await settled(fixture);
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('h2')?.textContent).toBe('My searches');
    const links = [...el.querySelectorAll('a')].map((a) => [a.textContent, a.getAttribute('href')]);
    expect(links).toEqual([
      ['Linux servers', '/saved-searches/linux'],
      ['All saved searches', '/saved-searches'],
    ]);
  });

  it('shows nothing without a star', async () => {
    TestBed.configureTestingModule({ providers: [...providers(new Api()), { provide: SavedQueriesApi, useValue: new FakeSaved() }] });
    const fixture = TestBed.createComponent(MySearches);
    await settled(fixture);
    expect((fixture.nativeElement as HTMLElement).textContent?.trim()).toBe('');
  });
});
