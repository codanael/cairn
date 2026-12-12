import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { Me } from './api';
import { ApiService, useAuth } from './api.service';
import { AUTH_BROWSER, Auth, AuthBrowser, PENDING_KEY } from './auth';
import { base64url, PendingSignIn } from './oidc';

// UX plan step U5: a person with a role who signs in on the start page of the UI lands on Home; a sign-in that
// started on another page goes back there; a person with no role stays on the no-role page.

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

class Browser implements AuthBrowser {
  href = 'http://cairn.test/ui/';
  replaced: string[] = [];
  store = new Map<string, string>();
  url(): URL {
    return new URL(this.href);
  }
  base(): string {
    return '/ui/';
  }
  go(): void {
    // the issuer: nothing to do in a unit test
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
    return 1_000_000;
  }
  later(): () => void {
    return () => undefined;
  }
}

const flush = () => new Promise((resolve) => setTimeout(resolve));

describe('landing after sign-in', () => {
  let browser: Browser;
  let http: HttpTestingController;
  let user: Me;

  beforeEach(() => {
    browser = new Browser();
    user = { auth_mode: 'oidc', subject: 's-ana', preferred_username: 'ana', name: 'Ana', roles: ['it-manager'], person_id: null };
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: AUTH_BROWSER, useValue: browser },
        {
          provide: ApiService,
          useValue: {
            config: () => Promise.resolve({ auth_mode: 'oidc', issuer: ISSUER, client_id: 'cairn-ui' }),
            me: () => Promise.resolve(user),
          },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    useAuth(null);
    http.verify();
  });

  /** Open `page`, go to the issuer, come back with a code, and answer the token request. */
  async function signInFrom(page: string): Promise<Auth> {
    browser.href = `http://cairn.test${page}`;
    const first = TestBed.inject(Auth);
    const started = first.start();
    await flush();
    http.expectOne(DISCOVERY_URL).flush(DISCOVERY);
    await started;
    const sent = JSON.parse(browser.store.get(PENDING_KEY) ?? 'null') as PendingSignIn;
    expect(sent.returnTo).toBe(page);
    // The issuer sends the browser back: the app loads again.
    TestBed.resetTestingModule();
    const providers = [
      provideHttpClient(),
      provideHttpClientTesting(),
      { provide: AUTH_BROWSER, useValue: browser },
      { provide: ApiService, useValue: { config: () => Promise.resolve({ auth_mode: 'oidc', issuer: ISSUER, client_id: 'cairn-ui' }), me: () => Promise.resolve(user) } },
    ];
    TestBed.configureTestingModule({ providers });
    http = TestBed.inject(HttpTestingController);
    browser.href = `http://cairn.test/ui/signed-in?code=c-1&state=${sent.state}`;
    const auth = TestBed.inject(Auth);
    const finished = auth.start();
    await flush();
    http.expectOne(DISCOVERY_URL).flush(DISCOVERY);
    await flush();
    http
      .expectOne(TOKEN_URL)
      .flush({ access_token: 'a-1', token_type: 'Bearer', expires_in: 300, id_token: jwt({ iss: ISSUER, aud: 'cairn-ui', sub: 's-ana', nonce: sent.nonce }) });
    await finished;
    return auth;
  }

  it('opens Home for a person with a role who signed in on the start page', async () => {
    const auth = await signInFrom('/ui/');
    expect(auth.status()).toBe('ready');
    expect(browser.replaced).toEqual(['/ui/', '/ui/home']);
  });

  it('goes back to the page asked for, also the item list with a search', async () => {
    await signInFrom('/ui/?q=db');
    expect(browser.replaced).toEqual(['/ui/?q=db']);
  });

  it('keeps a person with no role on the no-role page', async () => {
    user = { ...user, roles: [] };
    const auth = await signInFrom('/ui/');
    expect(auth.status()).toBe('no-role');
    expect(browser.replaced).toEqual(['/ui/']);
  });
});
