/**
 * Small pieces of OpenID Connect for the sign-in of the web UI (ADR 0007, ADR 0012): the authorization code flow
 * with PKCE (RFC 7636, S256), checks of the answers, and when to refresh. No state here: see `auth.ts`.
 */

/** The parts of the issuer's discovery document that the UI uses. */
export interface Discovery {
  issuer: string;
  authorization_endpoint: string;
  token_endpoint: string;
  end_session_endpoint?: string;
}

/** An answer of the token endpoint (RFC 6749 section 5.1, OIDC Core section 3.1.3.3). */
export interface TokenAnswer {
  access_token: string;
  token_type: string;
  expires_in?: number;
  refresh_token?: string;
  id_token?: string;
}

/** What the UI keeps in the session storage during the redirect to the issuer, and nothing more. */
export interface PendingSignIn {
  state: string;
  nonce: string;
  verifier: string;
  /** The page to open after the sign-in: a path of this site. */
  returnTo: string;
  /** True when a 401 of the API started this sign-in. */
  retry: boolean;
}

/** The text of `bytes` in base64url without padding (RFC 4648 section 5). */
export function base64url(bytes: Uint8Array): string {
  let text = '';
  for (const b of bytes) {
    text += String.fromCharCode(b);
  }
  return btoa(text).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

/** A random value of `size` bytes, as base64url: for the PKCE verifier, the state and the nonce. */
export function randomText(size = 32): string {
  return base64url(crypto.getRandomValues(new Uint8Array(size)));
}

/** The S256 code challenge of a PKCE verifier: base64url(SHA-256(verifier)) (RFC 7636 section 4.2). */
export async function codeChallenge(verifier: string): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier));
  return base64url(new Uint8Array(digest));
}

/** Scheme, host and port of a URL. */
function origin(url: string): string {
  return new URL(url).origin;
}

function isText(value: unknown): value is string {
  return typeof value === 'string' && value.length > 0;
}

/**
 * Check a discovery document. Its `issuer` must be ours, and its endpoints on the issuer's scheme, host and port,
 * like the API's check of `jwks_uri` (ADR 0011): a changed document cannot send the browser to another server.
 */
export function checkDiscovery(doc: unknown, issuer: string): Discovery {
  if (typeof doc !== 'object' || doc === null) {
    throw new Error('the discovery document is not a JSON object');
  }
  const d = doc as Record<string, unknown>;
  if (d['issuer'] !== issuer) {
    throw new Error('the discovery document names another issuer');
  }
  const authorization = d['authorization_endpoint'];
  const token = d['token_endpoint'];
  const endSession = d['end_session_endpoint'];
  if (!isText(authorization) || !isText(token)) {
    throw new Error('the discovery document has no authorization or token endpoint');
  }
  const endpoints = [authorization, token, ...(isText(endSession) ? [endSession] : [])];
  if (endpoints.some((url) => origin(url) !== origin(issuer))) {
    throw new Error('an endpoint of the discovery document is not on the issuer');
  }
  return {
    issuer,
    authorization_endpoint: authorization,
    token_endpoint: token,
    ...(isText(endSession) ? { end_session_endpoint: endSession } : {}),
  };
}

/** The URL of the issuer's sign-in page for the code flow with PKCE. */
export function authorizeUrl(
  discovery: Discovery,
  clientId: string,
  redirectUri: string,
  pending: PendingSignIn,
  challenge: string,
): string {
  const url = new URL(discovery.authorization_endpoint);
  url.searchParams.set('response_type', 'code');
  url.searchParams.set('client_id', clientId);
  url.searchParams.set('redirect_uri', redirectUri);
  url.searchParams.set('scope', 'openid profile');
  url.searchParams.set('state', pending.state);
  url.searchParams.set('nonce', pending.nonce);
  url.searchParams.set('code_challenge', challenge);
  url.searchParams.set('code_challenge_method', 'S256');
  return url.toString();
}

/** The URL of the issuer's sign-out page (OIDC RP-Initiated Logout). */
export function endSessionUrl(discovery: Discovery, clientId: string, idToken: string | null, redirectUri: string): string | null {
  if (!discovery.end_session_endpoint) {
    return null;
  }
  const url = new URL(discovery.end_session_endpoint);
  if (idToken) {
    url.searchParams.set('id_token_hint', idToken);
  }
  url.searchParams.set('post_logout_redirect_uri', redirectUri);
  url.searchParams.set('client_id', clientId);
  return url.toString();
}

/** The result of the issuer's redirect back to the UI. */
export type Callback = { ok: true; code: string } | { ok: false; error: string };

/**
 * Read the issuer's redirect back: the `state` must be the one we sent (else the answer is not ours), and an `iss`,
 * when given, must be our issuer (RFC 9207).
 */
export function readCallback(params: URLSearchParams, pending: PendingSignIn | null, issuer: string): Callback {
  if (!pending || params.get('state') !== pending.state) {
    return { ok: false, error: 'state' };
  }
  const iss = params.get('iss');
  if (iss !== null && iss !== issuer) {
    return { ok: false, error: 'issuer' };
  }
  const error = params.get('error');
  if (error) {
    return { ok: false, error };
  }
  const code = params.get('code');
  return code ? { ok: true, code } : { ok: false, error: 'no code' };
}

/** The claims of a JWT, without any check of its signature. */
export function jwtClaims(token: string): Record<string, unknown> {
  const parts = token.split('.');
  if (parts.length !== 3) {
    throw new Error('not a JWT');
  }
  const base64 = parts[1].replace(/-/g, '+').replace(/_/g, '/');
  const bytes = Uint8Array.from(atob(base64 + '='.repeat((4 - (base64.length % 4)) % 4)), (c) => c.charCodeAt(0));
  const claims: unknown = JSON.parse(new TextDecoder().decode(bytes));
  if (typeof claims !== 'object' || claims === null || Array.isArray(claims)) {
    throw new Error('the JWT claims are not an object');
  }
  return claims as Record<string, unknown>;
}

/**
 * Check the claims of an ID token: our issuer, our client in the audience, and, when the audience has other values
 * too or an `azp` is given, `azp` must be our client (OIDC Core section 3.1.3.7, rules 2 to 5).
 */
function checkIdToken(idToken: string, issuer: string, clientId: string): Record<string, unknown> {
  const claims = jwtClaims(idToken);
  const aud = claims['aud'];
  const audiences = Array.isArray(aud) ? aud : [aud];
  const azp = claims['azp'];
  if (claims['iss'] !== issuer || !audiences.includes(clientId)) {
    throw new Error('the ID token is not for this client');
  }
  if ((audiences.length > 1 || azp !== undefined) && azp !== clientId) {
    throw new Error('the ID token was issued to another client');
  }
  return claims;
}

/**
 * Check an answer of the token endpoint. The ID token comes straight from the issuer over TLS, so its signature is
 * not checked here (OIDC Core section 3.1.3.7, rule 6); its issuer, audience and nonce are. With `nonce` null (a
 * refresh), an ID token is optional, but when there is one its issuer and audience are checked too (section 12.2).
 * The API checks every access token itself (ADR 0011).
 */
export function checkTokens(answer: unknown, issuer: string, clientId: string, nonce: string | null): TokenAnswer {
  if (typeof answer !== 'object' || answer === null) {
    throw new Error('the token answer is not a JSON object');
  }
  const a = answer as Record<string, unknown>;
  if (!isText(a['access_token']) || !isText(a['token_type']) || a['token_type'].toLowerCase() !== 'bearer') {
    throw new Error('the token answer has no bearer access token');
  }
  const tokens: TokenAnswer = { access_token: a['access_token'], token_type: a['token_type'] };
  if (typeof a['expires_in'] === 'number' && a['expires_in'] > 0) {
    tokens.expires_in = a['expires_in'];
  }
  if (isText(a['refresh_token'])) {
    tokens.refresh_token = a['refresh_token'];
  }
  if (isText(a['id_token'])) {
    tokens.id_token = a['id_token'];
  }
  if (nonce !== null && !tokens.id_token) {
    // The answer to a code: it must hold an ID token for this sign-in.
    throw new Error('the token answer has no ID token');
  }
  if (tokens.id_token) {
    const claims = checkIdToken(tokens.id_token, issuer, clientId);
    if (nonce !== null && claims['nonce'] !== nonce) {
      throw new Error('the ID token is not for this sign-in');
    }
  }
  return tokens;
}

/** Lifetime of an access token when the issuer does not say (seconds). */
export const DEFAULT_LIFETIME = 300;

/**
 * How long to wait before refreshing a token that lives `lifetime` seconds, in milliseconds: 30 seconds before it
 * expires, but never later than half of its life, so short tokens are refreshed in time too.
 */
export function refreshDelay(lifetime: number = DEFAULT_LIFETIME): number {
  const seconds = Math.min(Math.max(lifetime - 30, lifetime / 2), lifetime);
  return Math.max(1, Math.floor(seconds * 1000));
}

/** A path of this site to open after a sign-in; anything else gives the home page. */
export function safeReturn(path: string | null | undefined, base: string): string {
  return path && path.startsWith(base) && !path.startsWith('//') && !path.includes('\\') ? path : base;
}
