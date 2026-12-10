import { TestBed } from '@angular/core/testing';
import { provideRouter, withComponentInputBinding } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { Feed, FeedImport, Me } from './api';
import { client } from './api/client.gen';
import { ApiError, ApiService, Change } from './api.service';
import { App } from './app';
import { routes } from './app.routes';
import { Auth } from './auth';
import { Feeds, countsText, feedStateText, importStateText } from './feeds';
import { FeedsApi } from './feeds-api';
import { settled } from './testing';

function anImport(id: number, extra: Partial<FeedImport> = {}): FeedImport {
  return {
    id,
    feed: 'kev',
    state: 'done',
    job_id: 3,
    started_at: '2026-12-10T06:20:00Z',
    finished_at: '2026-12-10T06:20:05Z',
    data_date: '2026-12-09T17:00:00Z',
    files_listed: 1,
    files_applied: 1,
    new: 2,
    changed: 0,
    unchanged: 5,
    withdrawn: 0,
    failed: 0,
    problems: [],
    error: null,
    ...extra,
  };
}

function feed(code: string, extra: Partial<Feed> = {}): Feed {
  return {
    code,
    label: code === 'kev' ? 'CISA known exploited vulnerabilities' : `OSV, ${code}`,
    kind: code === 'kev' ? 'kev' : 'osv',
    path: code,
    enabled: true,
    last_success_at: '2026-12-10T06:20:05Z',
    data_date: '2026-12-09T17:00:00Z',
    stale_since: null,
    documents: 1300,
    updated_by: null,
    updated_at: '2026-12-01T00:00:00Z',
    last_import: anImport(9),
    ...extra,
  };
}

class FakeFeeds {
  feedList: Feed[] | ApiError = [feed('kev'), feed('osv-maven', { enabled: false, last_import: null, data_date: null, documents: 0 })];
  importList: FeedImport[] | ApiError = [anImport(9)];
  importCalls: [string, number][] = [];
  writes: [string, boolean, Change][] = [];
  writeError: ApiError | null = null;

  feeds(): Promise<Feed[]> {
    return settle(this.feedList);
  }
  imports(feedCode = '', limit = 50): Promise<FeedImport[]> {
    this.importCalls.push([feedCode, limit]);
    return settle(this.importList);
  }
  setEnabled(code: string, enabled: boolean, change: Change): Promise<Feed> {
    this.writes.push([code, enabled, change]);
    return this.writeError ? Promise.reject(this.writeError) : Promise.resolve(feed(code, { enabled, updated_by: change.actor }));
  }
}

class FakeCore {
  myRights(): Promise<never[]> {
    return Promise.resolve([]);
  }
  myOrganizations(): Promise<{ organizations: never[]; scope_checked: boolean }> {
    return Promise.resolve({ organizations: [], scope_checked: false });
  }
}

function settle<T>(value: T | ApiError): Promise<T> {
  return value instanceof ApiError ? Promise.reject(value) : Promise.resolve(value);
}

async function open(fake: FakeFeeds, url = '/feeds', roles: string[] | null = null) {
  localStorage.clear();
  localStorage.setItem('cairn.author', 'Ana');
  TestBed.configureTestingModule({
    providers: [
      provideRouter(routes, withComponentInputBinding()),
      { provide: ApiService, useValue: new FakeCore() },
      { provide: FeedsApi, useValue: fake },
    ],
  });
  if (roles) {
    const auth = TestBed.inject(Auth);
    auth.mode.set('oidc');
    auth.user.set({ subject: 's-1', preferred_username: 'rita', name: 'Rita', roles } as unknown as Me);
  }
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl(url, Feeds);
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

function button(el: HTMLElement, label: string): HTMLButtonElement {
  const found = el.querySelector(`button[aria-label="${label}"]`);
  if (!(found instanceof HTMLButtonElement)) {
    throw new Error(`no button ${label}`);
  }
  return found;
}

function cells(el: HTMLElement, selector: string): string[][] {
  return [...el.querySelectorAll(selector)].map((r) => [...r.querySelectorAll('th, td')].map((c) => c.textContent?.replace(/\s+/g, ' ').trim() ?? ''));
}

describe('Feeds page', () => {
  it('lists the feeds with their state, the date of their data and their last import, in UTC', async () => {
    const fake = new FakeFeeds();
    const { el } = await open(fake);
    expect(el.querySelector('h1')?.textContent).toBe('Feeds');
    const [kev, osv] = cells(el, '#feeds tbody tr');
    expect(kev[0]).toContain('CISA known exploited vulnerabilities');
    expect(kev[1]).toBe('On');
    expect(kev[2]).toBe('2026-12-09 17:00');
    expect(kev[3]).toContain('Done 2026-12-10 06:20');
    expect(kev[3]).toContain('2 new');
    expect(kev[4]).toBe('1300');
    expect(osv.slice(1, 5)).toEqual(['Off', 'No data yet', 'Never', '0']);
    const heads = [...el.querySelectorAll('#feeds thead th')].map((h) => h.textContent?.trim());
    expect(heads).toEqual(expect.arrayContaining(['Date of the data (UTC)', 'Last import (UTC)']));
    expect(fake.importCalls[0]).toEqual(['', 50]);
  });

  it('marks a stale feed and a failed import, and lists the documents that could not be read', async () => {
    const fake = new FakeFeeds();
    fake.feedList = [
      feed('kev', {
        stale_since: '2026-12-12T06:40:00Z',
        last_import: anImport(10, { state: 'failed', error: 'the mirror has no file kev/manifest.json', new: 0 }),
      }),
    ];
    fake.importList = [
      anImport(11, { feed: 'osv-maven', failed: 60, problems: [{ key: 'GHSA-bad', problem: 'the document has no modified time that can be read' }] }),
    ];
    const { el } = await open(fake);
    const state = el.querySelector('#feeds tbody td');
    expect(state?.textContent?.trim()).toBe('On, no successful import for 48 hours');
    expect(state?.classList).toContain('field-error');
    expect(el.querySelector('#feeds')?.textContent).toContain('the mirror has no file kev/manifest.json');
    const imports = el.querySelector('#imports');
    expect(imports?.textContent).toContain('GHSA-bad: the document has no modified time that can be read');
    expect(imports?.textContent).toContain('Only the first 1 are kept.');
  });

  it('turns a feed off with the name given in this browser', async () => {
    const fake = new FakeFeeds();
    const { harness, el } = await open(fake);
    button(el, 'Turn off CISA known exploited vulnerabilities').click();
    await settled(harness.fixture);
    expect(fake.writes).toEqual([['kev', false, { actor: 'Ana' }]]);
    expect(el.querySelector('[role=status]')?.textContent).toContain('is off. It is no longer imported.');
    expect(button(el, 'Turn on CISA known exploited vulnerabilities')).toBeTruthy();
  });

  it('shows no switch to a user who is not an administrator, and says when a change is refused', async () => {
    const { el } = await open(new FakeFeeds(), '/feeds', ['rssi']);
    expect(el.querySelector('#feeds button')).toBeNull();
    expect(el.querySelectorAll('#feeds thead th').length).toBe(5);

    TestBed.resetTestingModule();
    const fake = new FakeFeeds();
    fake.writeError = new ApiError(403, 'only an administrator can turn a feed on or off');
    const admin = await open(fake);
    button(admin.el, 'Turn off CISA known exploited vulnerabilities').click();
    await settled(admin.harness.fixture);
    expect(admin.el.querySelector('[role=alert]')?.textContent).toContain('Only an administrator can turn a feed on or off.');
  });

  it('filters the imports by feed from the URL', async () => {
    const fake = new FakeFeeds();
    const { el } = await open(fake, '/feeds?feed=kev');
    expect(fake.importCalls.at(-1)).toEqual(['kev', 50]);
    const select = el.querySelector('select');
    expect(select?.value).toBe('kev');
  });

  it('shows a message when the lists cannot be loaded', async () => {
    const fake = new FakeFeeds();
    fake.feedList = new ApiError(500, '');
    fake.importList = new ApiError(null, '');
    const { el } = await open(fake);
    const alerts = [...el.querySelectorAll('[role=alert]')].map((a) => a.textContent ?? '');
    expect(alerts).toContain('The list of feeds could not be loaded: the server answered with an error (500).');
    expect(alerts).toContain('The list of imports could not be loaded: the server cannot be reached.');
  });
});

describe('Feeds words', () => {
  it('says what an import changed', () => {
    expect(countsText(anImport(1, { new: 2, changed: 1, withdrawn: 1, failed: 3 }))).toBe('2 new, 1 changed, 1 withdrawn, 3 could not be read');
    expect(countsText(anImport(1, { new: 0, files_applied: 0 }))).toBe('Nothing new in the mirror');
    expect(countsText(anImport(1, { new: 0 }))).toBe('No change');
    expect(importStateText({ state: 'running' })).toBe('Running');
    expect(importStateText({ state: 'failed' })).toBe('Failed');
  });

  it('says the state of a feed', () => {
    expect(feedStateText({ enabled: false, stale_since: '2026-12-01T00:00:00Z', last_success_at: null })).toBe('Off');
    expect(feedStateText({ enabled: true, stale_since: '2026-12-01T00:00:00Z', last_success_at: null })).toBe('On, never imported');
    expect(feedStateText({ enabled: true, stale_since: null, last_success_at: null })).toBe('On');
  });
});

describe('FeedsApi', () => {
  beforeEach(() => client.setConfig({ baseUrl: 'http://cairn.test' }));
  afterEach(() => {
    client.setConfig({ baseUrl: '' });
    vi.restoreAllMocks();
  });

  function reply(body: unknown): Response {
    return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }

  it('reads the imports of one feed and turns a feed off with the change headers', async () => {
    const fetch = vi.spyOn(globalThis, 'fetch').mockResolvedValue(reply([]));
    await new FeedsApi().imports('kev', 20);
    expect((fetch.mock.calls[0][0] as Request).url).toBe('http://cairn.test/feeds/imports?limit=20&feed=kev');
    fetch.mockResolvedValue(reply(feed('kev', { enabled: false })));
    await new FeedsApi().setEnabled('kev', false, { actor: 'Łukasz' });
    const request = fetch.mock.calls[1][0] as Request;
    expect(request.method).toBe('PATCH');
    expect(request.url).toBe('http://cairn.test/feeds/kev');
    expect(request.headers.get('X-Actor')).toBe('%C5%81ukasz');
    expect(await request.json()).toEqual({ enabled: false });
  });
});

describe('Main navigation', () => {
  it('links to the feeds page', async () => {
    TestBed.configureTestingModule({ providers: [provideRouter(routes), { provide: ApiService, useValue: new FakeCore() }] });
    const fixture = TestBed.createComponent(App);
    fixture.detectChanges();
    const nav = (fixture.nativeElement as HTMLElement).querySelector('nav[aria-label=Main]');
    expect(nav?.querySelector('a[href="/feeds"]')?.textContent).toBe('Feeds');
  });
});
