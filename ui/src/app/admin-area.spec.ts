import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { AREA_GROUPS, AREA_ITEMS, areaItemAt, areaLinks, hasArea } from './admin-items';
import { Me } from './api';
import { App } from './app';
import { routes } from './app.routes';
import { Auth, WRITER_ROLES } from './auth';
import { NAV_ITEMS, workLinks } from './nav-items';
import { profilesOf } from './profile';
import { FakeApi, providers, settled } from './testing';
import { PREFS_KEY } from './ui/prefs';

// The Administration area (UX plan step U3, section 4.2).

function fakeAuth(roles: string[] | null) {
  const user = signal<Me | null>(roles === null ? null : { auth_mode: 'oidc', subject: 's-1', preferred_username: 'ana', name: 'Ana Example', roles });
  return {
    mode: signal<'open' | 'oidc'>(roles === null ? 'open' : 'oidc'),
    status: signal('ready'),
    user,
    error: signal<string | null>(null),
    canWrite: computed(() => roles === null || roles.some((r) => WRITER_ROLES.includes(r))),
    displayName: computed(() => user()?.name ?? ''),
    signOut: vi.fn(),
    signInAgain: vi.fn(),
  };
}

function area(roles: string[] | null, allPages = false): string[] {
  const auth = fakeAuth(roles);
  return areaLinks(auth as never, profilesOf(auth.mode(), roles), allPages).map((i) => i.label);
}

function work(roles: string[] | null, allPages = false): string[] {
  const auth = fakeAuth(roles);
  return workLinks(auth as never, profilesOf(auth.mode(), roles), allPages).map((i) => i.label);
}

const SET_UP = ['Feeds', 'Identification rules', 'Which source wins', 'Data model', 'Lists', 'Uniqueness rules', 'Rights', 'Access', 'Jobs', 'API log'];
const ALL_AREA = AREA_ITEMS.map((i) => i.label);

describe('the Administration area, its links', () => {
  it('has five groups in the order of the plan, and the two new names', () => {
    expect(AREA_GROUPS).toEqual(['Data model', 'Sources', 'Quality', 'Access', 'System']);
    expect(ALL_AREA).toContain('Rights by role');
    expect(ALL_AREA).toContain('Access by organization');
    expect(ALL_AREA).not.toContain('Rights');
    expect(ALL_AREA).not.toContain('Access');
    for (const group of AREA_GROUPS) {
      expect(AREA_ITEMS.some((i) => i.group === group), group).toBe(true);
    }
  });

  it('links to routes that exist, each with one line on what it is for', () => {
    const paths = routes.map((r) => r.path);
    expect(paths).toContain('administration');
    for (const item of AREA_ITEMS) {
      expect(paths, item.route).toContain(item.route);
      expect(item.about.length, item.label).toBeGreaterThan(10);
      expect(item.about).toMatch(/\.$/);
    }
    expect(new Set(ALL_AREA).size).toBe(ALL_AREA.length);
  });

  it('keeps the address of every set-up page of the work navigation', () => {
    for (const label of SET_UP) {
      const route = NAV_ITEMS.find((i) => i.label === label)?.route;
      expect(route, label).toBeDefined();
      expect(areaItemAt(route!), label).toBeDefined();
    }
  });

  it('is for an administrator, Data care and "Everything", not for the other profiles', () => {
    expect(hasArea(['administrator'])).toBe(true);
    expect(hasArea(['data-care'])).toBe(true);
    expect(hasArea(['everything'])).toBe(true);
    for (const p of ['editor', 'security', 'reader'] as const) {
      expect(hasArea([p]), p).toBe(false);
    }
  });

  it('gives an administrator and open mode every part; Data care the parts of its work, without access and the API log', () => {
    expect(area(['admin'])).toEqual(ALL_AREA);
    expect(area(null)).toEqual(ALL_AREA);
    const importer = area(['importer']);
    expect(importer).toContain('Data model');
    expect(importer).toContain('Feeds');
    expect(importer).toContain('Jobs');
    expect(importer).not.toContain('Rights by role');
    expect(importer).not.toContain('Access by organization');
    expect(importer).not.toContain('API log');
    // "All pages": every part the person may see (the API log only for its readers).
    expect(area(['importer'], true)).toEqual(ALL_AREA.filter((l) => l !== 'API log'));
  });
});

describe('the work navigation with the Administration area', () => {
  it('has no set-up page for an administrator, but keeps the daily pages and their order', () => {
    const admin = work(['admin']);
    for (const label of SET_UP) {
      expect(admin, label).not.toContain(label);
    }
    expect(admin).toEqual(work(['importer']));
    expect(admin).toContain('Sources');
    expect(admin).toContain('Data quality');
  });

  it('is the full navigation of today with sign-in off and with "All pages"', () => {
    const all = NAV_ITEMS.map((i) => i.label);
    expect(work(null)).toEqual(all);
    expect(work(['admin'], true)).toEqual(all);
    expect(work(['admin', 'rssi'], true)).toEqual(all);
  });
});

describe('the side navigation and the Administration area', () => {
  afterEach(() => localStorage.clear());

  async function open(roles: string[] | null, url = '/') {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: Auth, useValue: fakeAuth(roles) }] });
    const fixture = TestBed.createComponent(App);
    const router = TestBed.inject(Router);
    await router.navigateByUrl(url);
    await settled(fixture);
    const el = fixture.nativeElement as HTMLElement;
    const nav = () => el.querySelector('nav[aria-label=Main]') as HTMLElement;
    const text = (e: Element | null) => (e?.textContent ?? '').replace(/\s+/g, ' ').trim();
    return {
      fixture,
      router,
      el,
      go: async (to: string) => {
        await router.navigateByUrl(to);
        await settled(fixture);
      },
      links: () => Array.from(nav().querySelectorAll('a.c-nav__link')).map(text),
      link: (name: string) => Array.from(nav().querySelectorAll('a')).find((a) => text(a) === name) as HTMLAnchorElement | undefined,
      current: () => text(nav().querySelector('a[aria-current=page]')),
      groups: () => Array.from(nav().querySelectorAll('.c-nav__group-label')).map(text),
      text,
    };
  }

  it('gives an administrator the link "Administration" at the bottom, and no set-up link', async () => {
    const { links, link } = await open(['admin']);
    expect(link('Administration')?.getAttribute('href')).toBe('/administration');
    expect(link('Administration')?.closest('.c-sidenav__foot')).not.toBeNull();
    expect(links()).not.toContain('Jobs');
    expect(links()).toContain('Sync runs');
  });

  it('gives no link "Administration" to the other profiles, unless "All pages" is on', async () => {
    for (const role of ['product-owner', 'rssi', 'risk-manager', 'it-manager']) {
      const { link } = await open([role]);
      expect(link('Administration'), role).toBeUndefined();
    }
    localStorage.setItem(PREFS_KEY, JSON.stringify({ allPages: true }));
    const { link } = await open(['rssi']);
    expect(link('Administration')).toBeDefined();
  });

  it('keeps the full navigation in open mode, adds the link, and keeps the work navigation on a set-up page opened by its address', async () => {
    const { links, link, current, go } = await open(null);
    expect(links()).toEqual(NAV_ITEMS.map((i) => i.label));
    expect(link('Administration')).toBeDefined();
    await go('/jobs');
    expect(links()).toEqual(NAV_ITEMS.map((i) => i.label));
    expect(current()).toBe('Jobs');
    expect(link('Back to Cairn')).toBeUndefined();
  });

  it('opens the area: "Back to Cairn", the index, the groups; the area stays from page to page; "Back to Cairn" leaves it', async () => {
    const { el, links, link, current, groups, go, text } = await open(null);
    await go('/administration');
    expect(text(el.querySelector('main h1'))).toBe('Administration');
    expect(link('Back to Cairn')?.getAttribute('href')).toBe('/');
    expect(current()).toBe('Administration');
    expect(groups()).toEqual([...AREA_GROUPS]);
    expect(links()).toEqual(['Administration', ...ALL_AREA]);
    expect(link('Administration')?.closest('.c-sidenav__foot')).toBeNull();
    expect(el.querySelector('button[role=switch]')).toBeNull();
    // The index page: each link with its line.
    const main = el.querySelector('main') as HTMLElement;
    expect(Array.from(main.querySelectorAll('h2')).map(text)).toEqual([...AREA_GROUPS]);
    for (const item of AREA_ITEMS) {
      const a = Array.from(main.querySelectorAll('a')).find((x) => text(x) === item.label);
      expect(a?.getAttribute('href'), item.label).toBe('/' + item.route);
      expect(text(a!.closest('li')), item.label).toContain(item.about);
    }
    await go('/jobs');
    expect(current()).toBe('Jobs');
    expect(link('Back to Cairn')).toBeDefined();
    await go('/rights');
    expect(current()).toBe('Rights by role');
    // A daily page of the area (Sources) keeps the area when the person comes from it.
    await go('/sources');
    expect(current()).toBe('Sources');
    expect(link('Back to Cairn')).toBeDefined();
    link('Back to Cairn')!.click();
    await go('/');
    expect(link('Back to Cairn')).toBeUndefined();
    expect(links()).toEqual(NAV_ITEMS.map((i) => i.label));
    // Out of the area, a set-up page opened by its address shows the work navigation again (open mode).
    await go('/jobs');
    expect(link('Back to Cairn')).toBeUndefined();
  });

  it('shows the area on a set-up page of an administrator, also by its address, and the work navigation on a daily page', async () => {
    const { link, current, go } = await open(['admin'], '/access');
    expect(link('Back to Cairn')).toBeDefined();
    expect(current()).toBe('Access by organization');
    await go('/');
    await go('/quality/rules/r1');
    expect(link('Back to Cairn')).toBeUndefined();
    expect(current()).toBe('Data quality');
  });

  it('gives Data care the parts of its work, and the work navigation on a page outside them', async () => {
    const { links, link, current, go } = await open(['importer'], '/feeds');
    expect(link('Back to Cairn')).toBeDefined();
    expect(current()).toBe('Feeds');
    expect(links()).not.toContain('Rights by role');
    await go('/');
    await go('/rights');
    expect(link('Back to Cairn')).toBeUndefined();
    expect(current()).toBe('Rights');
  });

  it('keeps the work navigation of a profile without the area on a set-up page (the page shown keeps its link)', async () => {
    const { link, current } = await open(['product-owner'], '/jobs');
    expect(link('Back to Cairn')).toBeUndefined();
    expect(current()).toBe('Jobs');
  });

  it('keeps the focus in the navigation when "Administration" or "Back to Cairn" swaps it (WCAG 2.4.3)', async () => {
    const { fixture, el, link, text } = await open(['admin']);
    document.body.appendChild(el);
    try {
      const admin = link('Administration')!;
      admin.focus();
      admin.click();
      await settled(fixture);
      await new Promise((r) => setTimeout(r));
      expect(link('Back to Cairn')).toBeDefined();
      expect(text(document.activeElement)).toBe('Administration');
      expect(document.activeElement?.getAttribute('aria-current')).toBe('page');
      const back = link('Back to Cairn')!;
      back.focus();
      back.click();
      await settled(fixture);
      await new Promise((r) => setTimeout(r));
      expect(link('Back to Cairn')).toBeUndefined();
      expect(text(document.activeElement)).toBe('Configuration items');
    } finally {
      el.remove();
    }
  });
});
