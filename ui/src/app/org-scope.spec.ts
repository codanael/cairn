import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, UrlSerializer } from '@angular/router';
import { ClassRights, Me, MyOrganizations, OrganizationNode } from './api';
import { App } from './app';
import { Auth, WRITER_ROLES } from './auth';
import { OrgScope, ScopedUrlSerializer, followsScope, scopeLabel, scopeOf, scopedFilterChoices, withinScope } from './org-scope';
import { organizationOptions } from './party';
import { Rights } from './rights';
import { FakeApi, providers, settled } from './testing';

// UX plan step U18: the organization scope of the top bar, kept in the address and carried by every address.

const R = '0190a000-0000-7000-8000-00000000000a';
const H = '0190a000-0000-7000-8000-00000000000b';
const E = '0190a000-0000-7000-8000-00000000000c';
const IT = '0190a000-0000-7000-8000-00000000000d';
const G = '0190a000-0000-7000-8000-00000000000e';
const SHOP = '0190a000-0000-7000-8000-00000000000f';

function mine(...ids: string[]): MyOrganizations {
  const names: Record<string, string> = { [R]: 'Retail', [H]: 'Health', [E]: 'Energy' };
  return {
    checked: true,
    all: false,
    default_organization_id: null,
    organizations: [
      { id: IT, name: 'Shared IT', level: 'read', granted: false, shared_read: true },
      ...ids.map((id) => ({ id, name: names[id], level: 'overseer' as const, granted: true, shared_read: false })),
    ],
  };
}

function node(id: string, name: string, depth: number): OrganizationNode {
  return { id, name, parent_id: null, depth, active: true, children: 0, teams: 0, people: 0 };
}

class ScopeApi extends FakeApi {
  orgs = mine(R, H, E);
  queries: unknown[] = [];
  myRights(): Promise<ClassRights[]> {
    return Promise.resolve([]);
  }
  myOrganizations(): Promise<MyOrganizations> {
    return Promise.resolve(this.orgs);
  }
  organizationTree(): Promise<OrganizationNode[]> {
    return Promise.resolve([node(G, 'Group', 0), node(IT, 'Shared IT', 1), node(R, 'Retail', 1), node(SHOP, 'Shop', 2), node(H, 'Health', 1), node(E, 'Energy', 1)]);
  }
  override listCis(query: unknown) {
    this.queries.push(query);
    return super.listCis(query);
  }
}

function fakeAuth() {
  const user = signal<Me | null>({ auth_mode: 'oidc', subject: 's-1', preferred_username: 'olga', name: 'Olga Overseer', roles: ['it-manager'] });
  return {
    mode: signal('oidc'),
    status: signal('ready'),
    user,
    error: signal<string | null>(null),
    canWrite: computed(() => user()?.roles.some((r) => WRITER_ROLES.includes(r)) ?? false),
    displayName: computed(() => user()?.name ?? ''),
    signOut: vi.fn(),
    signInAgain: vi.fn(),
  };
}

async function open(api = new ScopeApi(), url = '/') {
  localStorage.clear();
  TestBed.configureTestingModule({
    providers: [...providers(api), { provide: Auth, useValue: fakeAuth() }, { provide: UrlSerializer, useClass: ScopedUrlSerializer }],
  });
  const router = TestBed.inject(Router);
  TestBed.inject(OrgScope).follow(router);
  const fixture = TestBed.createComponent(App);
  await router.navigateByUrl(url);
  await settled(fixture);
  await settled(fixture);
  const el = fixture.nativeElement as HTMLElement;
  document.body.appendChild(el);
  shown.push(el);
  return { fixture, router, el, api };
}

function text(el: Element | null | undefined): string {
  return (el?.textContent ?? '').replace(/\s+/g, ' ').trim();
}

function scopeButton(el: HTMLElement): HTMLButtonElement | null {
  return el.querySelector<HTMLButtonElement>('header [data-tool="scope"]');
}

const shown: HTMLElement[] = [];
afterEach(() => shown.splice(0).forEach((n) => n.remove()));

describe('the organization scope', () => {
  it('reads the ids of the address in lower case, each once, and leaves out the bad ones', () => {
    expect(scopeOf(`${R.toUpperCase()}, ${H},${R},not-an-id`)).toEqual([R, H]);
    expect(scopeOf(null)).toEqual([]);
    expect(scopeOf('')).toEqual([]);
  });

  it('names the button by the organizations chosen, then by their number', () => {
    const orgs = mine(R, H, E).organizations;
    expect(scopeLabel([], orgs)).toBe('All organizations');
    expect(scopeLabel([R], orgs)).toBe('Retail');
    expect(scopeLabel([R, H], orgs)).toBe('Retail, Health');
    expect(scopeLabel([R, H, E], orgs)).toBe('3 organizations');
    expect(scopeLabel([G], orgs)).toBe('1 organization'); // not one the person reads
  });

  it('knows the pages that follow it', () => {
    expect(['/', '/?q=a', '/vulnerabilities', '/vulnerabilities/CVE-2021-44228', '/patches/RHSA-1', '/quality/rules/r-1'].every(followsScope)).toBe(true);
    expect(['/people', '/jobs', '/cis/1', '/quality-x', '/sync-runs?state=all', '/home'].some(followsScope)).toBe(false);
  });

  it('keeps the filter of the address in the choices: by its name outside the scope, else as another organization', async () => {
    const choices = organizationOptions(await new ScopeApi().organizationTree());
    expect(scopedFilterChoices(choices, [R], [IT], SHOP).map((c) => c.label.trim())).toEqual(['Shared IT', 'Retail', 'Shop']);
    expect(scopedFilterChoices(choices, [R], [IT], E).at(-1)).toEqual({ id: E, label: 'Energy (outside the organizations shown)' });
    expect(scopedFilterChoices(choices, [R], [IT], G).at(-1)).toEqual({ id: G, label: 'Group (outside the organizations shown)' });
    const gone = '0190a000-0000-7000-8000-0000000000ff';
    expect(scopedFilterChoices(choices, [R], [IT], gone).at(-1)).toEqual({ id: gone, label: 'Another organization (inactive or unknown)' });
    expect(scopedFilterChoices(choices, [], [IT], gone).at(-1)?.label).toBe('Another organization (inactive or unknown)');
    expect(scopedFilterChoices(choices, [R], [IT], null)).toEqual(withinScope(choices, [R], [IT]));
  });

  it('offers on a page only the organizations of the scope, those under them and the shared ones', async () => {
    const choices = organizationOptions(await new ScopeApi().organizationTree());
    expect(withinScope(choices, [], [IT]).map((c) => c.id)).toEqual([G, IT, R, SHOP, H, E]);
    expect(withinScope(choices, [R], [IT]).map((c) => c.id)).toEqual([IT, R, SHOP]);
    expect(withinScope(choices, [G], [IT]).map((c) => c.id)).toEqual([G, IT, R, SHOP, H, E]);
  });

  // Changed in the review of U18: the scope applies only when its control is drawn, so the person reads two
  // organizations here (before, the test took a scope with sign-in off).
  it('puts the scope on every address that has none, and keeps an address that names one', async () => {
    TestBed.configureTestingModule({
      providers: [...providers(new ScopeApi()), { provide: Auth, useValue: fakeAuth() }, { provide: UrlSerializer, useClass: ScopedUrlSerializer }],
    });
    await TestBed.inject(Rights).settled();
    const serializer = TestBed.inject(UrlSerializer);
    const scope = TestBed.inject(OrgScope);
    expect(scope.visible()).toBe(true);
    expect(serializer.serialize(serializer.parse('/people?q=a'))).toBe('/people?q=a');
    scope.take([R, H]);
    expect(serializer.serialize(serializer.parse('/people?q=a#top'))).toBe(`/people?q=a&org=${R},${H}#top`);
    expect(serializer.serialize(serializer.parse(`/?org=${E}`))).toBe(`/?org=${E}`);
  });

  it('is drawn for a person who reads more than one organization, and narrows the item list', async () => {
    const { el, fixture, router, api } = await open();
    const button = scopeButton(el);
    expect(text(button)).toBe('Organizations: All organizations');
    expect(api.queries.at(-1)).toMatchObject({ scope: undefined });
    button?.click();
    await settled(fixture);
    await settled(fixture);
    const panel = el.querySelector('#c-scope') as HTMLElement;
    expect(panel.getAttribute('aria-label')).toBe('Scope');
    const boxes = [...panel.querySelectorAll<HTMLInputElement>('input[type=checkbox]')];
    expect(boxes.map((b) => text(b.parentElement))).toEqual(['All my organizations', 'Retail', 'Health', 'Energy']);
    expect(boxes.every((b) => b.checked)).toBe(true);
    expect(document.activeElement).toBe(boxes[0]);
    expect(text(panel)).toContain('Shared IT is always shown: Shared IT.');
    boxes[3].click(); // Energy off
    await settled(fixture);
    const show = [...panel.querySelectorAll('button')].find((b) => text(b) === 'Show 2 organizations') as HTMLButtonElement;
    show.click();
    await settled(fixture);
    await settled(fixture);
    expect(router.url).toBe(`/?org=${R},${H}`);
    expect(api.queries.at(-1)).toMatchObject({ scope: [R, H] });
    expect(text(scopeButton(el))).toBe('Organizations: Retail, Health');
    expect(el.querySelector('#c-scope')).toBeNull();
    // Every internal link carries it, and so does an address opened without it.
    const nav = [...el.querySelectorAll<HTMLAnchorElement>('nav a[href]')];
    expect(nav.length).toBeGreaterThan(3);
    expect(nav.every((a) => a.getAttribute('href')?.includes(`org=${R},${H}`))).toBe(true);
    await router.navigateByUrl('/people');
    expect(router.url).toBe(`/people?org=${R},${H}`);
    await router.navigateByUrl('/');
    await settled(fixture);
    expect(api.queries.at(-1)).toMatchObject({ scope: [R, H] });
  });

  it('clears the page filter on a page that follows it, and "Show all organizations" removes it', async () => {
    const { el, fixture, router } = await open(new ScopeApi(), `/?organization=${SHOP}&org=${R}`);
    expect(text(scopeButton(el))).toBe('Organizations: Retail');
    const filter = [...el.querySelectorAll('label')].find((l) => text(l).startsWith('Organization '))?.querySelector('select');
    expect([...(filter?.options ?? [])].map((o) => text(o))).toEqual(['All organizations shown', 'Shared IT', 'Retail', 'Shop']);
    scopeButton(el)?.click();
    await settled(fixture);
    await settled(fixture);
    const panel = el.querySelector('#c-scope') as HTMLElement;
    const boxes = [...panel.querySelectorAll<HTMLInputElement>('input[type=checkbox]')];
    expect(boxes.map((b) => b.checked)).toEqual([false, true, false, false]);
    boxes[0].click(); // all
    await settled(fixture);
    const show = [...panel.querySelectorAll('button')].find((b) => text(b) === 'Show all organizations') as HTMLButtonElement;
    show.click();
    await settled(fixture);
    expect(router.url).toBe('/');
    expect(TestBed.inject(OrgScope).ids()).toEqual([]);
  });

  it('is not drawn for a person who reads one organization and the shared IT', async () => {
    const api = new ScopeApi();
    api.orgs = mine(R);
    const { el } = await open(api);
    expect(el.querySelector('header [role=toolbar]')).not.toBeNull();
    expect(scopeButton(el)).toBeNull();
    expect(el.querySelector('header [role=toolbar]')?.getAttribute('aria-label')).toBe('Date, display and account');
  });

  it('applies a scope of the address only when its control is drawn: not for a person who reads one organization', async () => {
    const api = new ScopeApi();
    api.orgs = mine(R);
    const { router, api: seen } = await open(api, `/?org=${H}`);
    expect(TestBed.inject(OrgScope).ids()).toEqual([]);
    expect(seen.queries.at(-1)).toMatchObject({ scope: undefined });
    expect(router.url).toBe('/');
    await router.navigateByUrl('/people');
    expect(router.url).toBe('/people');
  });

  it('nor when the organizations of the person cannot be read', async () => {
    const api = new ScopeApi();
    api.myOrganizations = () => Promise.reject(new Error('down'));
    const { el, router, api: seen } = await open(api, `/?org=${H}`);
    expect(scopeButton(el)).toBeNull();
    expect(seen.queries.at(-1)).toMatchObject({ scope: undefined });
    expect(router.url).toBe('/');
  });

  it('nor with sign-in off', async () => {
    localStorage.clear();
    const api = new ScopeApi();
    TestBed.configureTestingModule({ providers: [...providers(api), { provide: UrlSerializer, useClass: ScopedUrlSerializer }] });
    const router = TestBed.inject(Router);
    const scope = TestBed.inject(OrgScope);
    scope.follow(router);
    const fixture = TestBed.createComponent(App);
    await router.navigateByUrl(`/?org=${R},${H}`);
    await settled(fixture);
    await settled(fixture);
    expect(scope.visible()).toBe(false);
    expect(scope.ids()).toEqual([]);
    expect(scope.query()).toBeUndefined();
    expect(api.queries.at(-1)).toMatchObject({ scope: undefined });
    expect(router.url).toBe('/');
    const serializer = TestBed.inject(UrlSerializer);
    scope.take([R]);
    expect(serializer.serialize(serializer.parse(`/people?q=a&org=${H}`))).toBe('/people?q=a');
  });
});
