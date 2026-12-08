import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { ClientConfig, Me } from './api';
import { client } from './api/client.gen';
import { ApiError, ApiService, useAuth } from './api.service';
import { AUTH_BROWSER, Auth, AuthBrowser, PENDING_KEY, RETRY_WINDOW_MS } from './auth';
import { base64url, codeChallenge, PendingSignIn } from './oidc';

const ISSUER = 'https://sso.example.test/realms/cairn';
const DISCOVERY_URL = ISSUER + '/.well-known/openid-configuration';
const TOKEN_URL = ISSUER + '/protocol/openid-connect/token';
const DISCOVERY = {
  issuer: ISSUER,
  authorization_endpoint: ISSUER + '/protocol/openid-connect/auth',
  token_endpoint: TOKEN_URL,
  end_session_endpoint: ISSUER + '/protocol/openid-connect/logout',
  jwks_uri: ISSUER + '/protocol/openid-connect/certs',
};

function jwt(claims: Record<string, unknown>): string {
  const part = (doc: unknown) => base64url(new TextEncoder().encode(JSON.stringify(doc)));
  return `${part({ alg: 'RS256', kid: 'k' })}.${part(claims)}.c2ln`;
}

class FakeBrowser implements AuthBrowser {
  href = 'http://cairn.test/ui/cis/1?tab=x';
  went: string[] = [];
  replaced: string[] = [];
  store = new Map<string, string>();
  time = 1_000_000;
  timers: { run: () => void; ms: number; cancelled: boolean }[] = [];

  url(): URL {
    return new URL(this.href);
  }
  base(): string {
    return '/ui/';
  }
  go(url: string): void {
    this.went.push(url);
  }
  replace(path: string): void {
    this.replaced.push(path);
  }
  storage() {
    return {
      getItem: (k: string) => this.store.get(k) ?? null,
      setItem: (k: string, v: string) => void this.store.set(k, v),
      removeItem: (k: string) => void this.store.delete(k),
    };
  }
  now(): number {
    return this.time;
  }
  later(run: () => void, ms: number): () => void {
    const timer = { run, ms, cancelled: false };
    this.timers.push(timer);
    return () => (timer.cancelled = true);
  }
  /** The last timer that is still on. */
  timer() {
    return this.timers.filter((t) => !t.cancelled).at(-1);
  }
}

class FakeApi {
  config: ClientConfig = { auth_mode: 'oidc', issuer: ISSUER, client_id: 'cairn-ui' };
  user: Me | ApiError = { auth_mode: 'oidc', subject: 's-ana', preferred_username: 'ana', name: 'Ana Example', roles: ['product-owner'] };
  configCalls = 0;
  meCalls = 0;
  getConfig(): Promise<ClientConfig> {
    this.configCalls++;
    return Promise.resolve(this.config);
  }
}

const flush = () => new Promise((resolve) => setTimeout(resolve));

describe('Auth', () => {
  let browser: FakeBrowser;
  let api: FakeApi;
  let http: HttpTestingController;
  let auth: Auth;

  beforeEach(() => {
    browser = new FakeBrowser();
    api = new FakeApi();
    localStorage.clear();
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: AUTH_BROWSER, useValue: browser },
        {
          provide: ApiService,
          useValue: {
            config: () => api.getConfig(),
            me: () => {
              api.meCalls++;
              return api.user instanceof ApiError ? Promise.reject(api.user) : Promise.resolve(api.user);
            },
          },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    auth = TestBed.inject(Auth);
  });

  afterEach(() => {
    useAuth(null);
    http.verify();
  });

  async function start(): Promise<void> {
    const started = auth.start();
    await flush();
    http.expectOne(DISCOVERY_URL).flush(DISCOVERY);
    await started;
  }

  function pending(): PendingSignIn {
    return JSON.parse(browser.store.get(PENDING_KEY) ?? 'null') as PendingSignIn;
  }

  function idToken(nonce: string): string {
    return jwt({ iss: ISSUER, aud: 'cairn-ui', sub: 's-ana', nonce });
  }

  /** Start on a page, come back from the issuer with a code, and answer the token request. */
  async function signIn(expiresIn = 300): Promise<void> {
    await start();
    const sent = pending();
    browser.href = `http://cairn.test/ui/signed-in?code=c-1&state=${sent.state}`;
    browser.store.set(PENDING_KEY, JSON.stringify(sent));
    const finished = auth.start();
    await flush();
    http.expectOne(DISCOVERY_URL).flush(DISCOVERY);
    await flush();
    const exchange = http.expectOne(TOKEN_URL);
    exchange.flush({ access_token: 'access-1', token_type: 'Bearer', expires_in: expiresIn, refresh_token: 'refresh-1', id_token: idToken(sent.nonce) });
    await finished;
  }

  it('in open mode signs nobody in and lets everyone change data', async () => {
    api.config = { auth_mode: 'open', issuer: null, client_id: null };
    await auth.start();
    expect(auth.mode()).toBe('open');
    expect(auth.status()).toBe('ready');
    expect(auth.canWrite()).toBe(true);
    expect(await auth.accessToken()).toBeNull();
    expect(browser.went).toEqual([]);
  });

  it('says so when the settings cannot be read', async () => {
    api.getConfig = () => Promise.reject(new ApiError(null, ''));
    await auth.start();
    expect(auth.status()).toBe('error');
    expect(auth.error()).toContain('cannot be reached');
  });

  it('sends the browser to the issuer with PKCE S256, a random state and nonce, kept in sessionStorage only', async () => {
    await start();
    expect(auth.status()).toBe('redirecting');
    await vi.waitFor(() => expect(browser.went.length).toBe(1));
    const url = new URL(browser.went[0]);
    expect(url.origin + url.pathname).toBe(DISCOVERY.authorization_endpoint);
    const sent = pending();
    expect(sent.returnTo).toBe('/ui/cis/1?tab=x');
    expect(url.searchParams.get('state')).toBe(sent.state);
    expect(url.searchParams.get('nonce')).toBe(sent.nonce);
    expect(url.searchParams.get('code_challenge')).toBe(await codeChallenge(sent.verifier));
    expect(url.searchParams.get('code_challenge_method')).toBe('S256');
    expect(url.searchParams.get('redirect_uri')).toBe('http://cairn.test/ui/signed-in');
    expect(sent.verifier.length).toBeGreaterThanOrEqual(43);
    expect(sent.state).not.toBe(sent.nonce);
    expect(localStorage.length).toBe(0);
  });

  it('changes the code for tokens with the verifier, opens the page asked for, and keeps tokens in memory only', async () => {
    await start();
    const sent = pending();
    browser.href = `http://cairn.test/ui/signed-in?code=c-1&state=${sent.state}`;
    const finished = auth.start();
    await flush();
    http.expectOne(DISCOVERY_URL).flush(DISCOVERY);
    await flush();
    const exchange = http.expectOne(TOKEN_URL);
    expect(exchange.request.method).toBe('POST');
    const form = new URLSearchParams(exchange.request.body.toString());
    expect(form.get('grant_type')).toBe('authorization_code');
    expect(form.get('code')).toBe('c-1');
    expect(form.get('code_verifier')).toBe(sent.verifier);
    expect(form.get('redirect_uri')).toBe('http://cairn.test/ui/signed-in');
    expect(form.get('client_id')).toBe('cairn-ui');
    exchange.flush({ access_token: 'access-1', token_type: 'Bearer', expires_in: 300, refresh_token: 'refresh-1', id_token: idToken(sent.nonce) });
    await finished;
    expect(auth.status()).toBe('ready');
    expect(auth.displayName()).toBe('Ana Example');
    expect(auth.canWrite()).toBe(true);
    expect(browser.replaced).toEqual(['/ui/cis/1?tab=x']);
    expect(await auth.accessToken()).toBe('access-1');
    expect(browser.store.size).toBe(0);
    expect(localStorage.length).toBe(0);
  });

  it('refuses a callback with another state and asks for nothing', async () => {
    await start();
    browser.href = 'http://cairn.test/ui/signed-in?code=c-1&state=forged';
    const finished = auth.start();
    await flush();
    http.expectOne(DISCOVERY_URL).flush(DISCOVERY);
    await finished;
    http.expectNone(TOKEN_URL);
    expect(auth.status()).toBe('error');
    expect(await auth.accessToken()).toBeNull();
    expect(browser.store.has(PENDING_KEY)).toBe(false);
    expect(browser.replaced).toEqual(['/ui/signed-in']);
  });

  it('takes the code and state out of the URL when the token request fails', async () => {
    await start();
    const sent = pending();
    browser.href = `http://cairn.test/ui/signed-in?code=c-1&state=${sent.state}`;
    const finished = auth.start();
    await flush();
    http.expectOne(DISCOVERY_URL).flush(DISCOVERY);
    await flush();
    http.expectOne(TOKEN_URL).flush({ error: 'invalid_grant' }, { status: 400, statusText: 'Bad Request' });
    await finished;
    expect(auth.status()).toBe('error');
    expect(browser.replaced).toEqual(['/ui/signed-in']);
  });

  it('refuses tokens whose ID token has another nonce', async () => {
    await start();
    const sent = pending();
    browser.href = `http://cairn.test/ui/signed-in?code=c-1&state=${sent.state}`;
    const finished = auth.start();
    await flush();
    http.expectOne(DISCOVERY_URL).flush(DISCOVERY);
    await flush();
    http.expectOne(TOKEN_URL).flush({ access_token: 'a', token_type: 'Bearer', id_token: idToken('other') });
    await finished;
    expect(auth.status()).toBe('error');
    expect(await auth.accessToken()).toBeNull();
  });

  it('shows the no-role page to a user without a role in Cairn, and hides writes from readers', async () => {
    api.user = { auth_mode: 'oidc', subject: 's', preferred_username: 'nora', name: null, roles: [] };
    await signIn();
    expect(auth.status()).toBe('no-role');
    expect(auth.displayName()).toBe('nora');
    expect(auth.canWrite()).toBe(false);
  });

  it('a reader may not change data', async () => {
    api.user = { auth_mode: 'oidc', subject: 's', preferred_username: 'rita', name: 'Rita', roles: ['risk-manager'] };
    await signIn();
    expect(auth.status()).toBe('ready');
    expect(auth.canWrite()).toBe(false);
  });

  it('refreshes the token 30 seconds before it expires, with the refresh token', async () => {
    await signIn(300);
    const timer = browser.timer();
    expect(timer?.ms).toBe(270_000);
    timer?.run();
    await flush();
    const refresh = http.expectOne(TOKEN_URL);
    const form = new URLSearchParams(refresh.request.body.toString());
    expect(form.get('grant_type')).toBe('refresh_token');
    expect(form.get('refresh_token')).toBe('refresh-1');
    refresh.flush({ access_token: 'access-2', token_type: 'Bearer', expires_in: 300, refresh_token: 'refresh-2' });
    await flush();
    expect(await auth.accessToken()).toBe('access-2');
    expect(browser.timer()?.ms).toBe(270_000);
    expect(timer?.cancelled).toBe(true);
  });

  it('refreshes an expired token before a call, once for calls at the same time', async () => {
    await signIn(300);
    browser.time += 299_000; // the timer did not run (a sleeping tab)
    const first = auth.accessToken();
    const second = auth.accessToken();
    await flush();
    http.expectOne(TOKEN_URL).flush({ access_token: 'access-2', token_type: 'Bearer', expires_in: 300 });
    expect(await first).toBe('access-2');
    expect(await second).toBe('access-2');
  });

  it('signs in again when the refresh fails', async () => {
    await signIn(300);
    browser.went = [];
    browser.timer()?.run();
    await flush();
    http.expectOne(TOKEN_URL).flush({ error: 'invalid_grant' }, { status: 400, statusText: 'Bad Request' });
    await flush();
    expect(auth.status()).toBe('redirecting');
    await vi.waitFor(() => expect(browser.went.length).toBeGreaterThan(0));
    expect(browser.went[0]).toContain(DISCOVERY.authorization_endpoint);
  });

  it('starts a new sign-in on a 401, but does not loop when the API keeps refusing', async () => {
    await signIn();
    browser.href = 'http://cairn.test/ui/jobs';
    browser.went = [];
    auth.unauthorized();
    await flush();
    await vi.waitFor(() => expect(browser.went.length).toBe(1));
    expect(pending().retry).toBe(true);
    expect(pending().returnTo).toBe('/ui/jobs');

    // Back from the issuer, and the API refuses the new token at once.
    const sent = pending();
    browser.href = `http://cairn.test/ui/signed-in?code=c-2&state=${sent.state}`;
    const finished = auth.start();
    await flush();
    http.expectOne(DISCOVERY_URL).flush(DISCOVERY);
    await flush();
    http.expectOne(TOKEN_URL).flush({ access_token: 'access-3', token_type: 'Bearer', id_token: idToken(sent.nonce) });
    await finished;
    auth.unauthorized();
    await flush();
    await vi.waitFor(() => expect(browser.went.length).toBe(1));
    expect(auth.status()).toBe('error');

    // Later, a 401 signs in again.
    auth.status.set('ready');
    browser.time += RETRY_WINDOW_MS + 1;
    auth.unauthorized();
    await flush();
    await vi.waitFor(() => expect(browser.went.length).toBe(2));
  });

  it('does not bring the tokens back when the user signs out while a refresh runs', async () => {
    await signIn(300);
    browser.timer()?.run();
    await flush();
    const refresh = http.expectOne(TOKEN_URL);
    auth.signOut();
    refresh.flush({ access_token: 'access-2', token_type: 'Bearer', expires_in: 300, refresh_token: 'refresh-2' });
    await flush();
    expect(await auth.accessToken()).toBeNull();
    expect(browser.timers.filter((t) => !t.cancelled)).toEqual([]);
  });

  it('does not sign in again when a refresh fails after the user signed out', async () => {
    await signIn(300);
    browser.timer()?.run();
    await flush();
    const refresh = http.expectOne(TOKEN_URL);
    auth.signOut();
    auth.status.set('signed-out'); // as on the signed-out page
    browser.went = [];
    refresh.flush({ error: 'invalid_grant' }, { status: 400, statusText: 'Bad Request' });
    await flush();
    expect(auth.status()).toBe('signed-out');
    expect(browser.went).toEqual([]);
    expect(browser.store.has(PENDING_KEY)).toBe(false);
  });

  it('ignores a 401 on the signed-out page', async () => {
    browser.href = 'http://cairn.test/ui/signed-out';
    await start();
    auth.unauthorized();
    await flush();
    expect(auth.status()).toBe('signed-out');
    expect(browser.went).toEqual([]);
  });

  it('signs in again when a refreshed ID token is not for this client', async () => {
    await signIn(300);
    browser.went = [];
    browser.timer()?.run();
    await flush();
    http.expectOne(TOKEN_URL).flush({ access_token: 'access-2', token_type: 'Bearer', id_token: jwt({ iss: ISSUER, aud: 'other' }) });
    await flush();
    await flush();
    expect(auth.status()).toBe('redirecting');
    await vi.waitFor(() => expect(browser.went.length).toBeGreaterThan(0));
    expect(browser.went[0]).toContain(DISCOVERY.authorization_endpoint);
  });

  it('signs out at the issuer with the ID token and comes back to the signed-out page', async () => {
    await signIn();
    browser.went = [];
    auth.signOut();
    expect(auth.user()).toBeNull();
    expect(await auth.accessToken()).toBeNull();
    const url = new URL(browser.went[0]);
    expect(url.origin + url.pathname).toBe(DISCOVERY.end_session_endpoint);
    expect(url.searchParams.get('id_token_hint')).toContain('.');
    expect(url.searchParams.get('post_logout_redirect_uri')).toBe('http://cairn.test/ui/signed-out');
  });

  it('stays on the signed-out page until the user signs in', async () => {
    browser.href = 'http://cairn.test/ui/signed-out';
    await start();
    expect(auth.status()).toBe('signed-out');
    expect(browser.went).toEqual([]);
    await auth.signInAgain();
    expect(pending().returnTo).toBe('/ui/');
    await vi.waitFor(() => expect(browser.went.length).toBe(1));
  });
});

describe('API interceptor', () => {
  beforeEach(() => client.setConfig({ baseUrl: 'http://cairn.test' }));
  afterEach(() => {
    useAuth(null);
    client.setConfig({ baseUrl: '' });
    vi.restoreAllMocks();
  });

  function answer(status: number, body: unknown): Response {
    return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
  }

  it('sends the access token as a bearer token', async () => {
    useAuth({ token: () => Promise.resolve('tok-1'), unauthorized: () => undefined });
    const fetch = vi.spyOn(globalThis, 'fetch').mockResolvedValue(answer(200, { items: [], total: 0, limit: 50, offset: 0 }));
    await new ApiService().listCis({});
    expect((fetch.mock.calls[0][0] as Request).headers.get('Authorization')).toBe('Bearer tok-1');
  });

  it('sends no token with sign-in off', async () => {
    useAuth({ token: () => Promise.resolve(null), unauthorized: () => undefined });
    const fetch = vi.spyOn(globalThis, 'fetch').mockResolvedValue(answer(200, { items: [], total: 0, limit: 50, offset: 0 }));
    await new ApiService().listCis({});
    expect((fetch.mock.calls[0][0] as Request).headers.has('Authorization')).toBe(false);
  });

  it('reports a 401 so that sign-in starts again', async () => {
    const unauthorized = vi.fn();
    useAuth({ token: () => Promise.resolve('old'), unauthorized });
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(answer(401, { detail: 'token expired' }));
    await expect(new ApiService().listCis({})).rejects.toMatchObject({ status: 401 });
    expect(unauthorized).toHaveBeenCalledTimes(1);
  });
});
