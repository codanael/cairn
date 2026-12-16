import { DOCUMENT } from '@angular/common';
import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, InjectionToken, computed, inject, signal } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { firstValueFrom } from 'rxjs';
import { Me } from './api';
import { ApiError, ApiService, useAuth } from './api.service';
import {
  DEFAULT_LIFETIME,
  Discovery,
  PendingSignIn,
  TokenAnswer,
  authorizeUrl,
  checkDiscovery,
  checkTokens,
  codeChallenge,
  endSessionUrl,
  randomText,
  readCallback,
  refreshDelay,
  safeReturn,
} from './oidc';
import { after } from './ui/later';

/** Roles that may change data (ADR 0011). The API checks them too; the UI only hides what would be refused. */
export const WRITER_ROLES: readonly string[] = ['admin', 'importer', 'product-owner', 'operator'];

/** The pages of the sign-in, under the base path of the UI. */
export const CALLBACK_PAGE = 'signed-in';
export const SIGNED_OUT_PAGE = 'signed-out';
/**
 * The Home page (UX plan step U5), under the base path of the UI. A person with a role who signs in on the start page
 * of the UI lands there; a sign-in that started on another page goes back to that page. Sign-in off: the item list
 * stays the start page.
 */
export const HOME_PAGE = 'home';

/** The sessionStorage key of the sign-in in progress (PKCE verifier, state, nonce), removed on return. */
export const PENDING_KEY = 'cairn.sign-in';

/** After a sign-in that a 401 started, another 401 within this time is an error, not a new sign-in (no loop). */
export const RETRY_WINDOW_MS = 60_000;

/** Refresh a token this long before it expires when a call needs it (the timer usually refreshes it before). */
const EARLY_MS = 5_000;

/** What the sign-in needs from the browser; tests give their own. */
export interface AuthBrowser {
  /** The URL of the page. */
  url(): URL;
  /** The base path of the UI, for example `/ui/`. */
  base(): string;
  /** Leave the app for this URL (the issuer). */
  go(url: string): void;
  /** Change the URL of the page without loading it. */
  replace(path: string): void;
  /** Only for the sign-in in progress during the redirect: never tokens. */
  storage(): Pick<Storage, 'getItem' | 'setItem' | 'removeItem'> | null;
  now(): number;
  later(run: () => void, ms: number): () => void;
}

export const AUTH_BROWSER = new InjectionToken<AuthBrowser>('AUTH_BROWSER', {
  providedIn: 'root',
  factory: () => {
    const doc = inject(DOCUMENT);
    const win = doc.defaultView as Window;
    return {
      url: () => new URL(win.location.href),
      base: () => new URL(doc.baseURI).pathname,
      go: (url) => win.location.assign(url),
      replace: (path) => win.history.replaceState(null, '', path),
      storage: () => {
        try {
          return win.sessionStorage;
        } catch {
          return null;
        }
      },
      now: () => Date.now(),
      later: (run, ms) => after(ms, run),
    };
  },
});

/**
 * - `starting`: reading the settings, or finishing a sign-in;
 * - `redirecting`: the browser goes to the issuer;
 * - `ready`: the app can be used (sign-in off, or signed in with a role);
 * - `no-role`: signed in, but with no role in Cairn;
 * - `signed-out`: the user signed out;
 * - `error`: the sign-in failed; `error` says why.
 */
export type AuthStatus = 'starting' | 'redirecting' | 'ready' | 'no-role' | 'signed-out' | 'error';

interface Tokens {
  access: string;
  refresh: string | null;
  id: string | null;
  expiresAt: number;
}

const UNREACHABLE = 'Cairn cannot be reached. Reload the page to try again.';
const NOT_COMPLETED = 'The sign-in could not be completed. Sign in again.';

/**
 * Sign-in of the web UI (ADR 0007, ADR 0012). `GET /config` says the mode. In `open` mode nobody signs in and each
 * change asks for a name, as before. In `oidc` mode the UI signs in with the authorization code flow and PKCE, keeps
 * the tokens in memory only, refreshes them before they expire, and sends the access token to the API.
 */
@Injectable({ providedIn: 'root' })
export class Auth {
  private readonly api = inject(ApiService);
  private readonly http = inject(HttpClient);
  private readonly browser = inject(AUTH_BROWSER);

  /** Until `start` says otherwise: `open`, so screens work without sign-in (and unit tests need no set-up). */
  readonly mode = signal<'open' | 'oidc'>('open');
  readonly status = signal<AuthStatus>('ready');
  readonly user = signal<Me | null>(null);
  readonly error = signal<string | null>(null);
  /** True when the user may change data: always with sign-in off, else with a writer role. */
  readonly canWrite = computed(() => this.mode() === 'open' || (this.user()?.roles ?? []).some((r) => WRITER_ROLES.includes(r)));
  readonly displayName = computed(() => {
    const me = this.user();
    return me ? (me.name ?? me.preferred_username ?? me.subject ?? '') : '';
  });

  private issuer = '';
  private clientId = '';
  private discovery: Discovery | null = null;
  private tokens: Tokens | null = null;
  private cancelTimer: (() => void) | null = null;
  private refreshing: Promise<void> | null = null;
  private retryUntil = 0;

  /** Read the settings, then finish a sign-in, or start one. Runs once, before the first page shows. */
  async start(): Promise<void> {
    this.status.set('starting');
    let config;
    try {
      config = await this.api.config();
    } catch {
      this.fail(UNREACHABLE);
      return;
    }
    if (config.auth_mode !== 'oidc') {
      this.mode.set('open');
      this.status.set('ready');
      return;
    }
    this.mode.set('oidc');
    if (!config.issuer || !config.client_id) {
      this.fail(UNREACHABLE);
      return;
    }
    this.issuer = config.issuer;
    this.clientId = config.client_id;
    useAuth({ token: () => this.accessToken(), unauthorized: () => this.unauthorized() });
    try {
      const doc = await firstValueFrom(this.http.get<unknown>(this.issuer.replace(/\/$/, '') + '/.well-known/openid-configuration'));
      this.discovery = checkDiscovery(doc, this.issuer);
    } catch {
      this.fail('The sign-in service cannot be reached. Reload the page to try again.');
      return;
    }
    const url = this.browser.url();
    const base = this.browser.base();
    if (url.pathname === base + CALLBACK_PAGE) {
      await this.finish(url.searchParams);
    } else if (url.pathname === base + SIGNED_OUT_PAGE) {
      this.status.set('signed-out');
    } else {
      await this.signIn(url.pathname + url.search + url.hash, false);
    }
  }

  /** Sign in again from the signed-out or error page, then open the home page. */
  async signInAgain(): Promise<void> {
    if (!this.discovery) {
      this.browser.go(this.browser.base()); // the settings could not be read: start again
      return;
    }
    await this.signIn(this.browser.base(), false);
  }

  /** Forget the tokens and sign out at the issuer too, which then sends the browser to the signed-out page. */
  signOut(): void {
    const id = this.tokens?.id ?? null;
    this.forget();
    this.user.set(null);
    const back = this.browser.url().origin + this.browser.base() + SIGNED_OUT_PAGE;
    const url = this.discovery ? endSessionUrl(this.discovery, this.clientId, id, back) : null;
    if (url) {
      this.status.set('redirecting');
      this.browser.go(url);
    } else {
      this.status.set('signed-out');
    }
  }

  /** The access token for an API call, refreshed first if it is about to expire; null with sign-in off. */
  async accessToken(): Promise<string | null> {
    if (this.mode() !== 'oidc' || !this.tokens) {
      return null;
    }
    if (this.browser.now() >= this.tokens.expiresAt - EARLY_MS) {
      await this.refresh();
    }
    return this.tokens?.access ?? null;
  }

  /** The API answered 401: the token is no longer accepted. Sign in again, unless that just happened. */
  unauthorized(): void {
    const status = this.status();
    if (this.mode() !== 'oidc' || status === 'redirecting' || status === 'signed-out') {
      return;
    }
    this.forget();
    if (this.browser.now() < this.retryUntil) {
      this.fail('Cairn did not accept your sign-in. Sign in again, or ask a Cairn administrator if this happens again.');
      return;
    }
    const url = this.browser.url();
    void this.signIn(url.pathname + url.search + url.hash, true);
  }

  /** Use the refresh token now. Calls at the same time share one request. A failure starts a new sign-in. */
  refresh(): Promise<void> {
    this.refreshing ??= this.doRefresh().finally(() => (this.refreshing = null));
    return this.refreshing;
  }

  private async doRefresh(): Promise<void> {
    const current = this.tokens;
    if (!current?.refresh || !this.discovery) {
      this.unauthorized();
      return;
    }
    try {
      const answer = await this.post({ grant_type: 'refresh_token', refresh_token: current.refresh, client_id: this.clientId });
      if (this.tokens !== current) {
        return; // signed out (or signed in again) while the refresh ran: do not bring the old session back
      }
      const tokens = checkTokens(answer, this.issuer, this.clientId, null);
      this.keep({ ...tokens, refresh_token: tokens.refresh_token ?? current.refresh, id_token: tokens.id_token ?? current.id ?? undefined });
    } catch {
      if (this.tokens === current) {
        this.unauthorized();
      }
    }
  }

  private async signIn(returnTo: string, retry: boolean): Promise<void> {
    if (!this.discovery) {
      return;
    }
    this.status.set('redirecting');
    const pending: PendingSignIn = { state: randomText(), nonce: randomText(), verifier: randomText(), returnTo, retry };
    const challenge = await codeChallenge(pending.verifier);
    const storage = this.browser.storage();
    if (!storage) {
      this.fail('Sign-in needs the session storage of the browser. Allow it for this site and reload the page.');
      return;
    }
    storage.setItem(PENDING_KEY, JSON.stringify(pending));
    this.browser.go(authorizeUrl(this.discovery, this.clientId, this.redirectUri(), pending, challenge));
  }

  /** The issuer sent the browser back with a code: check it is ours, and change it for tokens. */
  private async finish(params: URLSearchParams): Promise<void> {
    const pending = this.takePending();
    const callback = readCallback(params, pending, this.issuer);
    if (!callback.ok || !pending || !this.discovery) {
      this.dropCallback();
      this.fail(callback.ok ? NOT_COMPLETED : callback.error === 'access_denied' ? 'The sign-in was cancelled.' : NOT_COMPLETED);
      return;
    }
    try {
      const answer = await this.post({
        grant_type: 'authorization_code',
        code: callback.code,
        redirect_uri: this.redirectUri(),
        client_id: this.clientId,
        code_verifier: pending.verifier,
      });
      this.keep(checkTokens(answer, this.issuer, this.clientId, pending.nonce));
    } catch {
      this.dropCallback();
      this.fail(NOT_COMPLETED);
      return;
    }
    this.retryUntil = pending.retry ? this.browser.now() + RETRY_WINDOW_MS : 0;
    const base = this.browser.base();
    const back = safeReturn(pending.returnTo, base);
    this.browser.replace(back);
    await this.loadUser();
    if (back === base && this.status() === 'ready') {
      this.browser.replace(base + HOME_PAGE);
    }
  }

  private async loadUser(): Promise<void> {
    try {
      const me = await this.api.me();
      this.user.set(me);
      this.status.set(me.roles.length > 0 ? 'ready' : 'no-role');
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 401)) {
        this.fail(UNREACHABLE); // a 401 has already started a new sign-in
      }
    }
  }

  private keep(answer: TokenAnswer): void {
    const lifetime = answer.expires_in ?? DEFAULT_LIFETIME;
    this.cancelTimer?.();
    this.tokens = {
      access: answer.access_token,
      refresh: answer.refresh_token ?? null,
      id: answer.id_token ?? null,
      expiresAt: this.browser.now() + lifetime * 1000,
    };
    this.cancelTimer = this.browser.later(() => void this.refresh(), refreshDelay(lifetime));
  }

  private forget(): void {
    this.cancelTimer?.();
    this.cancelTimer = null;
    this.tokens = null;
  }

  private takePending(): PendingSignIn | null {
    const storage = this.browser.storage();
    const raw = storage?.getItem(PENDING_KEY) ?? null;
    storage?.removeItem(PENDING_KEY);
    if (!raw) {
      return null;
    }
    try {
      const p = JSON.parse(raw) as Partial<PendingSignIn>;
      return typeof p.state === 'string' && typeof p.nonce === 'string' && typeof p.verifier === 'string'
        ? { state: p.state, nonce: p.nonce, verifier: p.verifier, returnTo: String(p.returnTo ?? ''), retry: p.retry === true }
        : null;
    } catch {
      return null;
    }
  }

  private post(form: Record<string, string>): Promise<unknown> {
    const endpoint = this.discovery?.token_endpoint ?? '';
    return firstValueFrom(this.http.post<unknown>(endpoint, new HttpParams({ fromObject: form })));
  }

  /** Take the code and state out of the URL of a failed callback: they are of no use, and should not stay in the history. */
  private dropCallback(): void {
    this.browser.replace(this.browser.base() + CALLBACK_PAGE);
  }

  private redirectUri(): string {
    return this.browser.url().origin + this.browser.base() + CALLBACK_PAGE;
  }

  private fail(message: string): void {
    this.forget();
    this.error.set(message);
    this.status.set('error');
  }
}

/** Pages that change data open only for users who may change data; the others go to the list. */
export const writersOnly: CanActivateFn = () => inject(Auth).canWrite() || inject(Router).parseUrl('/');
