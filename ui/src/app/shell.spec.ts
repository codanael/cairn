import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { Me } from './api';
import { App } from './app';
import { routes } from './app.routes';
import { Auth, AuthStatus, WRITER_ROLES } from './auth';
import { NAV_GROUPS, NAV_ITEMS, NOT_IN_NAV, currentItem } from './nav-items';
import { FakeApi, providers, settled } from './testing';
import { PREFS_KEY } from './ui/prefs';
import { findUrl } from './ui/top-bar';

// The words of docs/ui-design.md ("Cairn rules") that pages use for their own fields and buttons: the shell avoids
// them, so a test or a screen reader never finds two of them.
const LABEL_WORDS = ['Name', 'Class', 'Reason', 'Search', 'Show', 'State', 'Organization', 'Source', 'Kind', 'Result', 'File', 'Feed', 'Role', 'Who', 'Email', 'Language', 'Criticality', 'Package', 'Portal', 'Find by name'];
const BUTTON_WORDS = ['Show', 'Save', 'Create', 'Delete', 'Add', 'Cancel', 'Print', 'Export', 'Remove', 'Restore', 'Import', 'Activate'];
const LINK_WORDS = ['Jobs', 'Rights', 'Edit', 'Next', 'Previous'];

function fakeAuth(roles: string[] | null, status: AuthStatus = 'ready') {
  const user = signal<Me | null>(roles === null ? null : { auth_mode: 'oidc', subject: 's-1', preferred_username: 'ana', name: 'Ana Example', roles });
  return {
    mode: signal(roles === null ? 'open' : 'oidc'),
    status: signal(status),
    user,
    error: signal<string | null>(null),
    canWrite: computed(() => roles === null || roles.some((r) => WRITER_ROLES.includes(r))),
    displayName: computed(() => user()?.name ?? ''),
    signOut: vi.fn(),
    signInAgain: vi.fn(),
  };
}

async function open(roles: string[] | null, url = '/') {
  TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: Auth, useValue: fakeAuth(roles) }] });
  const fixture = TestBed.createComponent(App);
  const router = TestBed.inject(Router);
  await router.navigateByUrl(url);
  await settled(fixture);
  return { fixture, router, el: fixture.nativeElement as HTMLElement };
}

function text(el: Element | null): string {
  return (el?.textContent ?? '').replace(/\s+/g, ' ').trim();
}

function nav(el: HTMLElement): HTMLElement {
  return el.querySelector('nav[aria-label=Main]') as HTMLElement;
}

function toggle(el: HTMLElement, group: string): HTMLButtonElement {
  return Array.from(nav(el).querySelectorAll('button')).find((b) => text(b) === group) as HTMLButtonElement;
}

afterEach(() => localStorage.clear());

describe('navigation items', () => {
  it('give every route a link that stands for it, except the sign-in pages and "Page not found"', () => {
    for (const route of routes) {
      const path = route.path ?? '';
      if (NOT_IN_NAV.includes(path)) {
        continue;
      }
      const url = '/' + path.replace(/:\w+/g, 'x');
      expect(currentItem(url), `no navigation link for ${url}`).toBeDefined();
    }
  });

  it('link to routes that exist, each once, in a known group', () => {
    const paths = routes.map((r) => r.path);
    for (const item of NAV_ITEMS) {
      expect(paths).toContain(item.route);
      expect(item.group === null || NAV_GROUPS.includes(item.group)).toBe(true);
    }
    expect(new Set(NAV_ITEMS.map((i) => i.label)).size).toBe(NAV_ITEMS.length);
    expect(NAV_ITEMS.find((i) => i.label === 'Templates')?.group).toBe('Inventory');
  });

  it('find the link of a page from its URL, also on a page under it', () => {
    expect(currentItem('/')?.label).toBe('Configuration items');
    expect(currentItem('/?in=everywhere&q=db')?.label).toBe('Configuration items');
    expect(currentItem('/cis/019a/edit')?.label).toBe('Configuration items');
    expect(currentItem('/sources/vc/mapping')?.label).toBe('Sources');
    expect(currentItem('/sync-runs/7')?.label).toBe('Sync runs');
    expect(currentItem('/quality/rules/r1#x')?.label).toBe('Data quality');
    expect(currentItem('/searches')).toBeUndefined();
    expect(currentItem('/nothing/here')).toBeUndefined();
  });

  it('use no word of the pages in their group names', () => {
    for (const group of NAV_GROUPS) {
      for (const word of BUTTON_WORDS) {
        expect(group).not.toContain(word);
      }
    }
  });
});

describe('the shell', () => {
  it('uses no reserved word in its names, and adds no form, table, select, image, status or alert', async () => {
    const { el } = await open(['admin', 'rssi'], '/nothing/here');
    const shell = [nav(el), el.querySelector('header') as HTMLElement, el.querySelector('.c-skip-link') as HTMLElement];
    for (const part of shell) {
      for (const labelled of Array.from(part.querySelectorAll('[aria-label], label'))) {
        const name = labelled.getAttribute('aria-label') ?? text(labelled);
        for (const word of LABEL_WORDS) {
          expect(name, `label "${name}"`).not.toContain(word);
        }
      }
      for (const button of Array.from(part.querySelectorAll('button'))) {
        const name = text(button);
        for (const word of BUTTON_WORDS) {
          expect(name, `button "${name}"`).not.toContain(word);
        }
        expect(name).not.toBe('Search');
        expect(name).not.toMatch(/now$/);
      }
      expect(part.querySelector('form, table, select, img, [role=status], [role=alert], section h2')).toBeNull();
    }
    const otherLinks = [el.querySelector('.c-skip-link'), ...Array.from(el.querySelectorAll('header a, .c-sidenav__brand'))];
    for (const link of otherLinks) {
      for (const word of LINK_WORDS) {
        expect(text(link)).not.toContain(word);
      }
    }
  });

  it('marks the link of the page, also on a page under it', async () => {
    const { el, router, fixture } = await open(null, '/sync-runs/7');
    expect(text(nav(el).querySelector('a[aria-current=page]'))).toBe('Sync runs');
    await router.navigateByUrl('/cis/1');
    await settled(fixture);
    expect(text(nav(el).querySelector('a[aria-current=page]'))).toBe('Configuration items');
    expect(nav(el).querySelectorAll('a[aria-current]').length).toBe(1);
  });

  it('shows Import to writers only, and the API log to its readers only', async () => {
    // "All pages" on: the full navigation, so only the rights hide a link (UX plan U2: short navigation per role).
    localStorage.setItem(PREFS_KEY, JSON.stringify({ allPages: true }));
    const reader = await open(['risk-manager']);
    const links = (el: HTMLElement) => Array.from(nav(el).querySelectorAll('a')).map((a) => text(a));
    expect(links(reader.el)).not.toContain('Import');
    expect(links(reader.el)).not.toContain('API log');
    expect(links(reader.el)).toContain('Templates');
    TestBed.resetTestingModule();
    const admin = await open(['admin']);
    expect(links(admin.el)).toContain('Import');
    expect(links(admin.el)).toContain('API log');
  });

  it('opens all groups by default and writes nothing until the person closes one', async () => {
    const { el, fixture } = await open(null);
    for (const group of NAV_GROUPS) {
      expect(toggle(el, group).getAttribute('aria-expanded')).toBe('true');
    }
    expect(localStorage.length).toBe(0);
    toggle(el, 'Reports').click();
    await settled(fixture);
    expect(toggle(el, 'Reports').getAttribute('aria-expanded')).toBe('false');
    expect(JSON.parse(localStorage.getItem(PREFS_KEY) ?? '{}').closedGroups).toEqual(['Reports']);
  });

  it('keeps the group of the current page open, even when the person closed it before', async () => {
    localStorage.setItem(PREFS_KEY, JSON.stringify({ closedGroups: ['Sources', 'People'] }));
    const { el, fixture } = await open(null, '/sync-runs');
    expect(toggle(el, 'Sources').getAttribute('aria-expanded')).toBe('true');
    expect(toggle(el, 'People').getAttribute('aria-expanded')).toBe('false');
    // Closing it closes it on this page.
    toggle(el, 'Sources').click();
    await settled(fixture);
    expect(toggle(el, 'Sources').getAttribute('aria-expanded')).toBe('false');
  });

  it('opens the item list searched everywhere from "Find an item"', async () => {
    expect(findUrl('  srv  db-01 ')).toBe('/?in=everywhere&q=srv%20db-01');
    expect(findUrl('   ')).toBeNull();
    const { el, router, fixture } = await open(null, '/jobs');
    const input = el.querySelector('header input[type=search]') as HTMLInputElement;
    expect(el.querySelector('label[for=c-find]')?.textContent).toBe('Find an item');
    document.body.appendChild(el);
    try {
      input.focus();
      input.value = 'billing';
      input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
      await settled(fixture);
      expect(router.url).toBe('/?in=everywhere&q=billing');
    } finally {
      el.remove();
    }
  });

  it('opens and closes the navigation of a narrow window, with Escape too', async () => {
    const saved = window.matchMedia;
    window.matchMedia = ((query: string) => ({ matches: true, media: query, addEventListener: () => undefined, removeEventListener: () => undefined })) as never;
    try {
      const { el, fixture } = await open(null);
      const shell = el.querySelector('.c-shell') as HTMLElement;
      const button = Array.from(el.querySelectorAll('header button')).find((b) => text(b) === 'Navigation') as HTMLButtonElement;
      expect(button.getAttribute('aria-expanded')).toBe('false');
      expect(shell.getAttribute('data-nav')).toBeNull();
      button.click();
      await settled(fixture);
      expect(button.getAttribute('aria-expanded')).toBe('true');
      expect(shell.getAttribute('data-nav')).toBe('open');
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
      await settled(fixture);
      expect(shell.getAttribute('data-nav')).toBeNull();
      expect(button.getAttribute('aria-expanded')).toBe('false');
    } finally {
      window.matchMedia = saved;
    }
  });

  it('closes the overlay when one of its links is followed, also the link of the page shown, and focuses the page', async () => {
    const saved = window.matchMedia;
    window.matchMedia = ((query: string) => ({ matches: true, media: query, addEventListener: () => undefined, removeEventListener: () => undefined })) as never;
    const { el, fixture } = await open(null, '/jobs');
    document.body.appendChild(el);
    try {
      const shell = el.querySelector('.c-shell') as HTMLElement;
      const button = Array.from(el.querySelectorAll('header button')).find((b) => text(b) === 'Navigation') as HTMLButtonElement;
      const link = (name: string) => Array.from(nav(el).querySelectorAll('a')).find((a) => text(a) === name) as HTMLAnchorElement;
      for (const name of ['Jobs', 'Lists']) {
        button.click();
        await settled(fixture);
        expect(shell.getAttribute('data-nav')).toBe('open');
        await new Promise((done) => setTimeout(done)); // the focus goes into the overlay
        expect(document.activeElement).toBe(nav(el).querySelector('a'));
        link(name).focus();
        link(name).click();
        await settled(fixture);
        expect(shell.getAttribute('data-nav'), `after "${name}"`).toBeNull();
        expect(document.activeElement).toBe(el.querySelector('main'));
      }
    } finally {
      el.remove();
      window.matchMedia = saved;
    }
  });

  it('hides the navigation of a wide window with the same button', async () => {
    const { el, fixture } = await open(null);
    const button = Array.from(el.querySelectorAll('header button')).find((b) => text(b) === 'Navigation') as HTMLButtonElement;
    expect(button.getAttribute('aria-expanded')).toBe('true');
    button.click();
    await settled(fixture);
    expect(el.querySelector('.c-shell')?.getAttribute('data-nav')).toBe('hidden');
    expect(localStorage.length).toBe(0);
  });

  it('says which address has no page, also after going to another one', async () => {
    const { el, router, fixture } = await open(null, '/nothing/here');
    expect(text(el.querySelector('main h1'))).toBe('Page not found');
    expect(text(el.querySelector('main'))).toContain('/nothing/here');
    await router.navigateByUrl('/nothing/else');
    await settled(fixture);
    expect(text(el.querySelector('main'))).toContain('/nothing/else');
  });

  it('shows no navigation and no "Find an item" before the person may see the pages', async () => {
    TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: Auth, useValue: fakeAuth([], 'no-role') }] });
    const fixture = TestBed.createComponent(App);
    await settled(fixture);
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('nav')).toBeNull();
    expect(el.querySelector('input')).toBeNull();
    expect(text(el.querySelector('header'))).toContain('Cairn');
  });
});
