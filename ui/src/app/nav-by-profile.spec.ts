import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { Me } from './api';
import { App } from './app';
import { Auth, WRITER_ROLES } from './auth';
import { NAV_ITEMS, currentItem, navLinks } from './nav-items';
import { Profile, profilesOf } from './profile';
import { FakeApi, providers, settled } from './testing';
import { PREFS_KEY, Prefs } from './ui/prefs';

// The short navigation of each profile (ADR 0064, UX plan section 4.1, with the stand-ins of nav-items.ts).
const SHORT: Record<Exclude<Profile, 'everything'>, string[]> = {
  editor: ['Configuration items', 'Search', 'Locations', 'Templates', 'Vulnerabilities', 'Patches', 'Organizations', 'Teams', 'People', 'Dashboards', 'Data quality', 'End of support', 'Import'],
  security: ['Configuration items', 'Search', 'Software', 'Vulnerabilities', 'Patches', 'Organizations', 'Teams', 'People', 'Dashboards', 'Saved searches', 'End of support'],
  reader: ['Configuration items', 'Search', 'Locations', 'Vulnerabilities', 'Organizations', 'Teams', 'People', 'Dashboards', 'Saved searches', 'Data quality', 'End of support'],
  'data-care': ['To do', 'Configuration items', 'Search', 'Locations', 'Software', 'Product models', 'Templates', 'Organizations', 'Teams', 'People', 'Dashboards', 'Saved searches', 'Data quality', 'End of support', 'Sources', 'Sync runs', 'Import'],
  // UX plan step U15: "To do" stands for Records to review, Records to link and Duplicates (only with "All pages").
  administrator: NAV_ITEMS.filter((i) => !['Vulnerabilities', 'Patches', 'Records to review', 'Records to link', 'Duplicates'].includes(i.label)).map((i) => i.label),
};
const ROLE: Record<Exclude<Profile, 'everything'>, string> = {
  editor: 'product-owner',
  security: 'rssi',
  reader: 'it-manager',
  'data-care': 'importer',
  administrator: 'admin',
};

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

function labels(roles: string[] | null, allPages = false, url?: string): string[] {
  const auth = fakeAuth(roles);
  const current = url === undefined ? undefined : currentItem(url);
  return navLinks(auth as never, profilesOf(auth.mode(), roles), allPages, current).map((i) => i.label);
}

const ALL = NAV_ITEMS.map((i) => i.label);

describe('navLinks', () => {
  it('gives each profile its short navigation, in the order of today', () => {
    for (const [profile, role] of Object.entries(ROLE) as [Exclude<Profile, 'everything'>, string][]) {
      const expected = ALL.filter((l) => SHORT[profile].includes(l));
      // The API log is for admin and rssi only; Import for writers only (as before).
      const want = expected.filter((l) => l !== 'API log' || role === 'admin');
      expect(labels([role]), profile).toEqual(want);
    }
  });

  it('keeps the set-up pages out of the short navigation of everyone but an administrator', () => {
    const setUp = ['Data model', 'Lists', 'Uniqueness rules', 'Rights', 'Access', 'Jobs', 'API log', 'Identification rules', 'Which source wins', 'Feeds'];
    for (const role of ['product-owner', 'rssi', 'risk-manager', 'it-manager', 'importer']) {
      for (const page of setUp) {
        expect(labels([role]), `${role}: ${page}`).not.toContain(page);
      }
    }
    for (const page of setUp) {
      expect(labels(['admin'])).toContain(page);
    }
  });

  it('gives the union of the profiles of a person with several roles', () => {
    const both = labels(['rssi', 'importer']);
    for (const l of [...labels(['rssi']), ...labels(['importer'])]) {
      expect(both).toContain(l);
    }
    expect(both).toContain('Patches');
    expect(both).toContain('Sync runs');
  });

  it('gives every link with sign-in off, and with "All pages", as before', () => {
    expect(labels(null)).toEqual(ALL);
    expect(labels(['admin', 'rssi'], true)).toEqual(ALL);
    const reader = labels(['risk-manager'], true);
    expect(reader).toEqual(ALL.filter((l) => l !== 'Import' && l !== 'API log'));
  });

  it('always has the link of the page shown', () => {
    expect(labels(['risk-manager'])).not.toContain('Jobs');
    expect(labels(['risk-manager'], false, '/jobs')).toContain('Jobs');
    expect(labels(['product-owner'], false, '/sources/vc/mapping')).toContain('Sources');
    // Not a link the person may not see, even on its page (the route sends them away).
    expect(labels(['risk-manager'], false, '/import')).not.toContain('Import');
  });

  it('gives every link a known profile, but the pages that "To do" stands for', () => {
    const known: Profile[] = ['editor', 'security', 'reader', 'data-care', 'administrator'];
    // UX plan step U15: these pages are reached from "To do" (and with "All pages"), in no short navigation.
    const underTodo = ['Records to review', 'Records to link', 'Duplicates'];
    for (const item of NAV_ITEMS) {
      if (underTodo.includes(item.label)) {
        expect(item.profiles, item.label).toEqual([]);
        continue;
      }
      expect(item.profiles.length, item.label).toBeGreaterThan(0);
      expect(item.profiles.every((p) => known.includes(p))).toBe(true);
    }
  });

  it('gives Data care and an administrator "To do" first, and keeps the pages it stands for on their own page', () => {
    expect(labels(['importer'])[0]).toBe('To do');
    expect(labels(['admin'])[0]).toBe('To do');
    expect(labels(['product-owner'])).not.toContain('To do');
    expect(labels(['importer'], false, '/sync-review')).toContain('Records to review');
    expect(labels(['importer'], true)).toContain('Duplicates');
  });
});

describe('Prefs "All pages"', () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => localStorage.clear());

  it('is off, and written only when the person changes it', () => {
    TestBed.resetTestingModule();
    const p = TestBed.inject(Prefs);
    expect(p.allPages()).toBe(false);
    p.setAllPages(false);
    p.setTheme('dark');
    expect(JSON.parse(localStorage.getItem(PREFS_KEY)!)).toEqual({ theme: 'dark', density: 'compact', closedGroups: [] });
    expect('allPages' in JSON.parse(localStorage.getItem(PREFS_KEY)!)).toBe(false);
    p.setAllPages(true);
    expect(JSON.parse(localStorage.getItem(PREFS_KEY)!).allPages).toBe(true);
    TestBed.resetTestingModule();
    expect(TestBed.inject(Prefs).allPages()).toBe(true);
  });

  it('ignores a value that is not true or false', () => {
    localStorage.setItem(PREFS_KEY, JSON.stringify({ allPages: 'yes' }));
    TestBed.resetTestingModule();
    expect(TestBed.inject(Prefs).allPages()).toBe(false);
  });
});

describe('the side navigation by profile', () => {
  afterEach(() => localStorage.clear());

  async function open(roles: string[] | null, url = '/') {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: Auth, useValue: fakeAuth(roles) }] });
    const fixture = TestBed.createComponent(App);
    await TestBed.inject(Router).navigateByUrl(url);
    await settled(fixture);
    const el = fixture.nativeElement as HTMLElement;
    const nav = () => el.querySelector('nav[aria-label=Main]') as HTMLElement;
    return {
      fixture,
      links: () => Array.from(nav().querySelectorAll('a.c-nav__link')).map((a) => (a.textContent ?? '').trim()),
      toggle: () => nav().querySelector('button[role=switch]') as HTMLButtonElement | null,
    };
  }

  it('shows the short navigation and the switch "All pages", off; on, it shows every link and is kept', async () => {
    const { fixture, links, toggle } = await open(['risk-manager']);
    expect(links()).not.toContain('Jobs');
    expect(links()).toContain('Vulnerabilities');
    const sw = toggle()!;
    expect(sw.textContent).toContain('All pages');
    expect(sw.textContent).toContain('Off');
    expect(sw.getAttribute('aria-checked')).toBe('false');
    expect(localStorage.length).toBe(0);
    sw.click();
    await settled(fixture);
    expect(sw.getAttribute('aria-checked')).toBe('true');
    expect(links()).toContain('Jobs');
    expect(links()).toContain('Identification rules');
    expect(JSON.parse(localStorage.getItem(PREFS_KEY)!).allPages).toBe(true);
    sw.click();
    await settled(fixture);
    expect(links()).not.toContain('Jobs');
  });

  it('shows the link of the page shown, marked current, even outside the profile', async () => {
    const { links } = await open(['product-owner'], '/jobs');
    expect(links()).toContain('Jobs');
  });

  it('has no switch with sign-in off, and every link', async () => {
    const { links, toggle } = await open(null);
    expect(toggle()).toBeNull();
    expect(links()).toEqual(ALL);
  });
});
