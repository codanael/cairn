import {
  Discovery,
  PendingSignIn,
  authorizeUrl,
  base64url,
  checkDiscovery,
  checkTokens,
  codeChallenge,
  endSessionUrl,
  jwtClaims,
  randomText,
  readCallback,
  refreshDelay,
  safeReturn,
} from './oidc';

const ISSUER = 'https://sso.example.test/realms/cairn';
const DISCOVERY: Discovery = {
  issuer: ISSUER,
  authorization_endpoint: ISSUER + '/protocol/openid-connect/auth',
  token_endpoint: ISSUER + '/protocol/openid-connect/token',
  end_session_endpoint: ISSUER + '/protocol/openid-connect/logout',
};
const PENDING: PendingSignIn = { state: 'st-1', nonce: 'no-1', verifier: 'v', returnTo: '/ui/', retry: false };

/** An unsigned JWT with these claims: the UI never checks signatures, the API does. */
function jwt(claims: Record<string, unknown>): string {
  const part = (doc: unknown) => base64url(new TextEncoder().encode(JSON.stringify(doc)));
  return `${part({ alg: 'RS256', kid: 'k' })}.${part(claims)}.c2ln`;
}

describe('PKCE', () => {
  it('computes the S256 challenge of RFC 7636, appendix B', async () => {
    expect(await codeChallenge('dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk')).toBe('E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM');
  });

  it('makes random base64url values of 32 bytes, different each time', () => {
    const values = new Set(Array.from({ length: 20 }, () => randomText()));
    expect(values.size).toBe(20);
    for (const v of values) {
      expect(v).toMatch(/^[A-Za-z0-9_-]{43}$/);
    }
  });

  it('asks the issuer for a code with the S256 challenge, the state and the nonce', () => {
    const url = new URL(authorizeUrl(DISCOVERY, 'cairn-ui', 'http://cairn.test/ui/signed-in', PENDING, 'chal'));
    expect(url.origin + url.pathname).toBe(DISCOVERY.authorization_endpoint);
    const p = url.searchParams;
    expect(p.get('response_type')).toBe('code');
    expect(p.get('client_id')).toBe('cairn-ui');
    expect(p.get('redirect_uri')).toBe('http://cairn.test/ui/signed-in');
    expect(p.get('scope')).toContain('openid');
    expect(p.get('state')).toBe('st-1');
    expect(p.get('nonce')).toBe('no-1');
    expect(p.get('code_challenge')).toBe('chal');
    expect(p.get('code_challenge_method')).toBe('S256');
    expect(p.has('code_verifier')).toBe(false);
  });
});

describe('callback', () => {
  it('accepts the code only with our state', () => {
    expect(readCallback(new URLSearchParams('code=c1&state=st-1'), PENDING, ISSUER)).toEqual({ ok: true, code: 'c1' });
    expect(readCallback(new URLSearchParams('code=c1&state=other'), PENDING, ISSUER)).toEqual({ ok: false, error: 'state' });
    expect(readCallback(new URLSearchParams('code=c1'), PENDING, ISSUER)).toEqual({ ok: false, error: 'state' });
    expect(readCallback(new URLSearchParams('code=c1&state=st-1'), null, ISSUER)).toEqual({ ok: false, error: 'state' });
  });

  it('refuses another issuer (RFC 9207) and passes on errors', () => {
    expect(readCallback(new URLSearchParams(`code=c1&state=st-1&iss=${encodeURIComponent('https://evil.test')}`), PENDING, ISSUER).ok).toBe(false);
    expect(readCallback(new URLSearchParams(`code=c1&state=st-1&iss=${encodeURIComponent(ISSUER)}`), PENDING, ISSUER).ok).toBe(true);
    expect(readCallback(new URLSearchParams('error=access_denied&state=st-1'), PENDING, ISSUER)).toEqual({ ok: false, error: 'access_denied' });
  });
});

describe('discovery', () => {
  it('keeps the endpoints of our issuer', () => {
    expect(checkDiscovery({ ...DISCOVERY, jwks_uri: 'x' }, ISSUER)).toEqual(DISCOVERY);
  });

  it('refuses a document of another issuer or with endpoints elsewhere', () => {
    expect(() => checkDiscovery({ ...DISCOVERY, issuer: 'https://other.test' }, ISSUER)).toThrow();
    expect(() => checkDiscovery({ ...DISCOVERY, token_endpoint: 'https://evil.test/token' }, ISSUER)).toThrow();
    expect(() => checkDiscovery({ ...DISCOVERY, authorization_endpoint: undefined }, ISSUER)).toThrow();
    expect(() => checkDiscovery('nope', ISSUER)).toThrow();
  });

  it('signs out with the ID token and the page to come back to', () => {
    const url = new URL(endSessionUrl(DISCOVERY, 'cairn-ui', 'id.tok.en', 'http://cairn.test/ui/signed-out') ?? '');
    expect(url.searchParams.get('id_token_hint')).toBe('id.tok.en');
    expect(url.searchParams.get('post_logout_redirect_uri')).toBe('http://cairn.test/ui/signed-out');
    expect(endSessionUrl({ ...DISCOVERY, end_session_endpoint: undefined }, 'cairn-ui', null, 'x')).toBeNull();
  });
});

describe('tokens', () => {
  const id = (claims: Record<string, unknown>) => jwt({ iss: ISSUER, aud: 'cairn-ui', nonce: 'no-1', ...claims });
  const answer = (idToken: string) => ({ access_token: 'acc', token_type: 'Bearer', expires_in: 300, refresh_token: 'ref', id_token: idToken });

  it('reads claims of a JWT', () => {
    expect(jwtClaims(jwt({ sub: 'é' }))['sub']).toBe('é');
    expect(() => jwtClaims('a.b')).toThrow();
  });

  it('accepts an answer whose ID token is for this client, issuer and nonce', () => {
    expect(checkTokens(answer(id({})), ISSUER, 'cairn-ui', 'no-1')).toEqual(answer(id({})));
    expect(checkTokens(answer(id({ aud: ['account', 'cairn-ui'], azp: 'cairn-ui' })), ISSUER, 'cairn-ui', 'no-1').access_token).toBe('acc');
    expect(checkTokens(answer(id({ azp: 'cairn-ui' })), ISSUER, 'cairn-ui', 'no-1').access_token).toBe('acc');
  });

  it('with several audiences, or any azp, requires azp to be this client', () => {
    expect(() => checkTokens(answer(id({ aud: ['account', 'cairn-ui'] })), ISSUER, 'cairn-ui', 'no-1')).toThrow();
    expect(() => checkTokens(answer(id({ aud: ['account', 'cairn-ui'], azp: 'account' })), ISSUER, 'cairn-ui', 'no-1')).toThrow();
    expect(() => checkTokens(answer(id({ azp: 'other' })), ISSUER, 'cairn-ui', 'no-1')).toThrow();
  });

  it('checks the issuer and audience of an ID token given with a refresh, which needs no nonce', () => {
    const refreshed = (claims: Record<string, unknown>) => answer(jwt({ iss: ISSUER, aud: 'cairn-ui', ...claims }));
    expect(checkTokens(refreshed({}), ISSUER, 'cairn-ui', null).id_token).toContain('.');
    expect(() => checkTokens(refreshed({ iss: 'https://evil.test' }), ISSUER, 'cairn-ui', null)).toThrow();
    expect(() => checkTokens(refreshed({ aud: 'other' }), ISSUER, 'cairn-ui', null)).toThrow();
    expect(() => checkTokens(refreshed({ aud: ['other', 'cairn-ui'] }), ISSUER, 'cairn-ui', null)).toThrow();
  });

  it('refuses a wrong nonce, audience or issuer, a missing ID token, or no bearer token', () => {
    expect(() => checkTokens(answer(id({ nonce: 'other' })), ISSUER, 'cairn-ui', 'no-1')).toThrow();
    expect(() => checkTokens(answer(id({ aud: 'other' })), ISSUER, 'cairn-ui', 'no-1')).toThrow();
    expect(() => checkTokens(answer(id({ iss: 'https://evil.test' })), ISSUER, 'cairn-ui', 'no-1')).toThrow();
    expect(() => checkTokens({ access_token: 'a', token_type: 'Bearer' }, ISSUER, 'cairn-ui', 'no-1')).toThrow();
    expect(() => checkTokens({ access_token: 'a', token_type: 'mac' }, ISSUER, 'cairn-ui', null)).toThrow();
    expect(checkTokens({ access_token: 'a', token_type: 'bearer' }, ISSUER, 'cairn-ui', null).access_token).toBe('a');
  });
});

describe('refresh timing', () => {
  it('refreshes 30 seconds before expiry, or at half the life of short tokens', () => {
    expect(refreshDelay(300)).toBe(270_000);
    expect(refreshDelay(60)).toBe(30_000);
    expect(refreshDelay(6)).toBe(3_000);
    expect(refreshDelay()).toBe(270_000);
    expect(refreshDelay(0)).toBe(1);
  });
});

describe('return path', () => {
  it('only goes back to a page of the UI', () => {
    expect(safeReturn('/ui/cis/1?x=1', '/ui/')).toBe('/ui/cis/1?x=1');
    expect(safeReturn('//evil.test/ui/', '/ui/')).toBe('/ui/');
    expect(safeReturn('https://evil.test/ui/', '/ui/')).toBe('/ui/');
    expect(safeReturn(null, '/ui/')).toBe('/ui/');
  });
});
