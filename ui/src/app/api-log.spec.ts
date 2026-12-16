import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, convertToParamMap, provideRouter, withComponentInputBinding } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { ApiCall, ApiCallPage, Me } from './api';
import { filtersOf, mayReadApiLog, paramsText, queryOf } from './api-log';
import { ApiCallQuery, ApiError, ApiService } from './api.service';
import { App } from './app';
import { routes } from './app.routes';
import { Auth, WRITER_ROLES } from './auth';
import { FakeApi, settled } from './testing';
import { PREFS_KEY } from './ui/prefs';

/** An Auth stand-in: `null` roles means sign-in off. */
function fakeAuth(roles: string[] | null) {
  const user = signal<Me | null>(
    roles === null ? null : { auth_mode: 'oidc', subject: 's-1', preferred_username: 'ada', name: 'Ada Admin', roles },
  );
  return {
    mode: signal(roles === null ? 'open' : 'oidc'),
    status: signal('ready'),
    user,
    error: signal<string | null>(null),
    canWrite: computed(() => roles === null || roles.some((r) => WRITER_ROLES.includes(r))),
    displayName: computed(() => user()?.name ?? ''),
    signOut: vi.fn(),
    signInAgain: vi.fn(),
  };
}

function apiCall(id: number, extra: Partial<ApiCall> = {}): ApiCall {
  return {
    id,
    at: '2026-12-08T10:15:30Z',
    method: 'PATCH',
    route: '/cis/{ci_id}',
    path_params: { ci_id: '0193-abc' },
    status: 200,
    actor: 'ana',
    actor_subject: 'sub-ana',
    roles: ['product-owner'],
    origin: 'ui',
    client_id: 'cairn-ui',
    request_id: '00000000-0000-0000-0000-000000000001',
    trace_id: null,
    duration_ms: 12,
    change_set_id: 77,
    ...extra,
  };
}

/** The part of ApiService the API log page uses. */
class FakeLogApi extends FakeApi {
  answer: ApiCallPage | ApiError = { items: [apiCall(2), apiCall(1, { method: 'POST', route: '/cis', path_params: {}, status: 403, actor: 'rita', roles: ['risk-manager'], origin: 'api', change_set_id: null })], limit: 50, offset: 0, more: false };
  queries: ApiCallQuery[] = [];

  apiCalls(query: ApiCallQuery): Promise<ApiCallPage> {
    this.queries.push(query);
    return this.answer instanceof ApiError ? Promise.reject(this.answer) : Promise.resolve(this.answer);
  }
}

function setUp(roles: string[] | null, api = new FakeLogApi()) {
  TestBed.configureTestingModule({
    providers: [provideRouter(routes, withComponentInputBinding()), { provide: ApiService, useValue: api }, { provide: Auth, useValue: fakeAuth(roles) }],
  });
  return api;
}

async function open(roles: string[] | null, url = '/api-log', api = new FakeLogApi()) {
  setUp(roles, api);
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl(url);
  await settled(harness.fixture);
  return { harness, api, el: harness.routeNativeElement as HTMLElement };
}

function navLinks(el: HTMLElement): string[] {
  return Array.from(el.querySelectorAll('nav[aria-label=Main] a')).map((a) => a.textContent?.trim() ?? '');
}

describe('API log page', () => {
  it('lists the calls, newest first, with who, the route, the result and the change set', async () => {
    const { el, api } = await open(['admin']);
    expect(el.querySelector('h1')?.textContent).toBe('API log');
    const rows = el.querySelectorAll('tbody tr');
    expect(rows.length).toBe(2);
    expect(rows[0].textContent).toContain('2026-12-08 10:15:30');
    expect(rows[0].textContent).toContain('PATCH /cis/{ci_id}');
    expect(rows[0].textContent).toContain('ci_id: 0193-abc');
    expect(rows[0].textContent).toContain('ana');
    expect(rows[0].textContent).toContain('Web UI');
    expect(rows[0].textContent).toContain('77');
    expect(rows[1].querySelector('td.field-error')?.textContent?.trim()).toBe('403');
    expect(rows[1].textContent).toContain('rita');
    expect(api.queries[0]).toEqual({ limit: 50, offset: 0 });
    expect(el.querySelector('nav[aria-label=Pages]')).toBeNull();
  });

  it('sends the filters from the URL to the API', async () => {
    const { api } = await open(['rssi'], '/api-log?actor=rita&route=/cis&result=refused&from=2026-12-01&to=2026-12-07&offset=50');
    expect(api.queries.at(-1)).toEqual({
      actor: 'rita',
      route: '/cis',
      status: [401, 403],
      from: '2026-12-01T00:00:00Z',
      to: '2026-12-08T00:00:00.000Z',
      limit: 50,
      offset: 50,
    });
  });

  it('applies the filters of the form and pages through older calls', async () => {
    const api = new FakeLogApi();
    api.answer = { items: [apiCall(3)], limit: 50, offset: 0, more: true };
    const { harness, el } = await open(['admin'], '/api-log', api);
    const form = el.querySelector('form') as HTMLFormElement;
    (form.querySelector('input[name=actor]') as HTMLInputElement).value = 'ana';
    (form.querySelector('select[name=result]') as HTMLSelectElement).value = '201';
    form.dispatchEvent(new Event('submit'));
    await settled(harness.fixture);
    expect(TestBed.inject(Router).url).toBe('/api-log?actor=ana&result=201');
    expect(api.queries.at(-1)).toEqual({ actor: 'ana', status: [201], limit: 50, offset: 0 });

    const older = Array.from(el.querySelectorAll('button')).find((b) => b.textContent?.trim() === 'Older') as HTMLButtonElement;
    older.click();
    await settled(harness.fixture);
    expect(api.queries.at(-1)).toEqual({ actor: 'ana', status: [201], limit: 50, offset: 50 });
  });

  it('says when nothing matches, and when the log cannot be read', async () => {
    const api = new FakeLogApi();
    api.answer = { items: [], limit: 50, offset: 0, more: false };
    const { el } = await open(['admin'], '/api-log', api);
    expect(el.textContent).toContain('No calls match.');

    TestBed.resetTestingModule();
    const failing = new FakeLogApi();
    failing.answer = new ApiError(500, '');
    const second = await open(['admin'], '/api-log', failing);
    expect(second.el.querySelector('[role=alert]')?.textContent).toContain('The API log could not be loaded: the server answered with an error (500).');
  });

  it('sends other roles to the home page', async () => {
    setUp(['product-owner']);
    const harness = await RouterTestingHarness.create();
    await harness.navigateByUrl('/api-log');
    // Changed for UX plan step U9: the item list at "/" then opens the default view of an editor, "My items".
    expect(TestBed.inject(Router).url).toBe('/?view=mine');
  });
});

describe('API log navigation', () => {
  for (const [roles, shown] of [
    [['admin'], true],
    [['rssi'], true],
    [null, true],
    [['product-owner'], false],
    [['risk-manager', 'it-manager', 'importer'], false],
  ] as [string[] | null, boolean][]) {
    it(`${shown ? 'shows' : 'hides'} the link for ${roles === null ? 'sign-in off' : roles.join(', ')}`, async () => {
      // "All pages" on: the full navigation, so only the rights hide the link (UX plan U2: short navigation per role).
      localStorage.setItem(PREFS_KEY, JSON.stringify({ allPages: true }));
      setUp(roles);
      const fixture = TestBed.createComponent(App);
      await settled(fixture);
      expect(navLinks(fixture.nativeElement as HTMLElement).includes('API log')).toBe(shown);
      expect(navLinks(fixture.nativeElement as HTMLElement)).toContain('Jobs');
      localStorage.clear();
    });
  }
});

describe('API log words', () => {
  it('reads the filters safely from the URL', () => {
    const f = filtersOf(convertToParamMap({ result: 'nonsense', from: '1 Dec', offset: '-5', actor: 'ana' }));
    expect(f).toEqual({ actor: 'ana', route: '', result: '', from: '', to: '', offset: 0 });
    expect(queryOf(f)).toEqual({ actor: 'ana', limit: 50, offset: 0 });
  });

  it('ends the last day at the next midnight, also at the end of a month', () => {
    expect(queryOf({ actor: '', route: '', result: '', from: '', to: '2026-12-31', offset: 0 }).to).toBe('2027-01-01T00:00:00.000Z');
  });

  it('lists the parameters of the route', () => {
    expect(paramsText({ path_params: { name: 'cleanup_api_log' } })).toBe('name: cleanup_api_log');
    expect(paramsText({ path_params: {} })).toBe('');
  });

  it('lets administrators and the RSSI read the log', () => {
    expect(mayReadApiLog({ mode: signal('oidc'), user: signal({ roles: ['rssi'] }) } as never)).toBe(true);
    expect(mayReadApiLog({ mode: signal('oidc'), user: signal({ roles: ['importer'] }) } as never)).toBe(false);
    expect(mayReadApiLog({ mode: signal('open'), user: signal(null) } as never)).toBe(true);
  });
});
