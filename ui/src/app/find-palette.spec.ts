import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { CiPage, Me, PersonPage, TeamPage } from './api';
import { App } from './app';
import { Auth, WRITER_ROLES } from './auth';
import { FindApi } from './find-api';
import { cveId, cvePrefix, findActions, findPages, matches, typedWords } from './find-pages';
import { FakeApi, providers, settled } from './testing';
import { exactOne, sayFound } from './ui/combobox';
import { findUrl } from './ui/top-bar';

// UX plan step U8: "Find an item" with groups (items, vulnerabilities, people and teams, pages, actions), an exact
// match that opens on Enter, and Ctrl+K.

function fakeAuth(roles: string[], mode: 'oidc' | 'open' = 'oidc') {
  const user = signal<Me | null>({ auth_mode: mode, subject: 's-1', preferred_username: 'ana', name: 'Ana Example', roles });
  return {
    mode: signal(mode),
    status: signal('ready'),
    user,
    error: signal<string | null>(null),
    canWrite: computed(() => mode === 'open' || (user()?.roles.some((r) => WRITER_ROLES.includes(r)) ?? false)),
    displayName: computed(() => user()?.name ?? ''),
    signOut: vi.fn(),
    signInAgain: vi.fn(),
  };
}

const stamp = { created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z' };

class PaletteApi extends FakeApi {
  people: string[] = [];
  teams: string[] = [];
  listPeople(): Promise<PersonPage> {
    return Promise.resolve({ items: this.people.map((name, i) => ({ id: `p-${i}`, name })) as never, total: this.people.length, limit: 3, offset: 0 });
  }
  listTeams(): Promise<TeamPage> {
    return Promise.resolve({ items: this.teams.map((name, i) => ({ id: `t-${i}`, name })) as never, total: this.teams.length, limit: 3, offset: 0 });
  }
}

function cis(names: string[]): CiPage {
  return { items: names.map((name, i) => ({ id: `id-${i}`, name, class: 'application', lifecycle: 'in_service', ...stamp })) as never, total: names.length, limit: 6, offset: 0 };
}

const cveCalls: string[] = [];
const fakeFind = {
  cves: (q: string) => {
    cveCalls.push(q);
    return Promise.resolve([{ code: 'CVE-2021-44228', severity: 'critical' }, { code: 'CVE-2021-45046', severity: 'high' }] as never);
  },
};

async function open(api: FakeApi, roles = ['product-owner'], url = '/dashboards') {
  TestBed.configureTestingModule({
    providers: [...providers(api), { provide: Auth, useValue: fakeAuth(roles) }, { provide: FindApi, useValue: fakeFind }],
  });
  const fixture = TestBed.createComponent(App);
  const router = TestBed.inject(Router);
  await router.navigateByUrl(url);
  await settled(fixture);
  const el = fixture.nativeElement as HTMLElement;
  document.body.appendChild(el);
  return { fixture, router, el };
}

function text(el: Element | null): string {
  return (el?.textContent ?? '').replace(/\s+/g, ' ').trim();
}

function key(target: EventTarget, k: string, init: KeyboardEventInit = {}): KeyboardEvent {
  const e = new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true, ...init });
  target.dispatchEvent(e);
  return e;
}

const wait = (ms: number) => new Promise((done) => setTimeout(done, ms));

/** Types the words in "Find an item" and waits for the suggestions. */
async function type(el: HTMLElement, fixture: { whenStable(): Promise<unknown> }, words: string): Promise<HTMLInputElement> {
  const input = el.querySelector('#c-find') as HTMLInputElement;
  input.focus();
  key(input, words[0]); // the first key loads the suggestions
  input.value = words;
  await settled(fixture as never);
  input.dispatchEvent(new Event('input'));
  await wait(260);
  await settled(fixture as never);
  return input;
}

function groups(el: HTMLElement): Record<string, string[]> {
  const out: Record<string, string[]> = {};
  for (const g of Array.from(el.querySelectorAll('[role=listbox] [role=group]'))) {
    const label = el.querySelector(`#${g.getAttribute('aria-labelledby')}`);
    out[text(label)] = Array.from(g.querySelectorAll('[role=option] .c-combobox__name')).map(text);
  }
  return out;
}

describe('Find an item, with groups', () => {
  beforeEach(() => (cveCalls.length = 0));

  it('reads a CVE id, and sends Enter on one to its page, even before the suggestions are loaded', () => {
    expect(cveId('cve-2021-44228')).toBe('CVE-2021-44228');
    expect(cveId(' CVE-2024-1234 ')).toBe('CVE-2024-1234');
    expect(cveId('CVE-2024-12')).toBeNull();
    expect(cveId('log4j')).toBeNull();
    expect(cvePrefix('CVE-2021-4')).toBe(true);
    expect(cvePrefix('CVE-')).toBe(false);
    expect(findUrl('cve-2021-44228')).toBe('/vulnerabilities/CVE-2021-44228');
    expect(findUrl('billing')).toBe('/?in=everywhere&q=billing');
  });

  it('offers the pages the person may open, those of the profile first, and the actions their rights allow', () => {
    const reader = fakeAuth(['risk-manager']) as unknown as Auth;
    const writer = fakeAuth(['product-owner']) as unknown as Auth;
    const admin = fakeAuth(['admin']) as unknown as Auth;
    const labels = (a: Auth) => findPages(a).map((p) => p.label);
    // A rare page stays one step away: the reader may open Rights, outside the profile, after the pages of the profile.
    expect(labels(reader)).toContain('Rights');
    expect(labels(reader).indexOf('Vulnerabilities')).toBeLessThan(labels(reader).indexOf('Rights'));
    expect(labels(reader)[0]).toBe('Home');
    // Rights decide: the API log for admin and rssi, Import and "New item" for writers.
    expect(labels(reader)).not.toContain('API log');
    expect(labels(admin)).toContain('API log');
    expect(findActions(reader).map((a) => a.label)).not.toContain('New item');
    expect(findActions(reader).map((a) => a.label)).not.toContain('Import a CSV file');
    expect(findActions(writer).map((a) => a.label)).toEqual(expect.arrayContaining(['New item', 'Import a CSV file', 'New dashboard']));
    expect(findActions(writer).map((a) => a.label)).not.toContain('New team');
    expect(findActions(admin).map((a) => a.label)).toContain('New team');
    // The page that an action opens is left to the action.
    expect(labels(writer)).not.toContain('Import');
    // Found by the start of a word, of its name in the Administration area too.
    const rights = findPages(admin).find((p) => p.label === 'Rights')!;
    expect(matches(rights, typedWords('rig'))).toBe(true);
    expect(matches(rights, typedWords('by role'))).toBe(true);
    expect(matches(rights, typedWords('ights'))).toBe(false);
  });

  it('says the count of each kind found, and the one Enter opens', () => {
    const s = (noun: 'item' | 'page', name: string, exact = false) => ({ key: name, name, detail: '', url: '/', exact, noun });
    const two = [
      { key: 'items' as const, label: 'Items', options: [s('item', 'a'), s('item', 'b')] },
      { key: 'pages' as const, label: 'Pages', options: [s('page', 'Rights', true)] },
    ];
    expect(sayFound(two, exactOne(two))).toBe('2 items, 1 page found. Enter opens Rights');
    expect(sayFound([], undefined)).toBe('No suggestion for these words');
    const both = [{ key: 'items' as const, label: 'Items', options: [s('item', 'a', true), s('item', 'A', true)] }];
    expect(exactOne(both)).toBeUndefined();
  });

  it('lists the suggestions in labelled groups, and Down goes from one group to the next', async () => {
    const api = new PaletteApi();
    api.page = cis(['team-portal']);
    api.teams = ['Team Billing'];
    const { el, fixture, router } = await open(api, ['admin']);
    try {
      const input = await type(el, fixture, 'team');
      expect(input.getAttribute('aria-expanded')).toBe('true');
      const list = el.querySelector(`#${input.getAttribute('aria-controls')}`) as HTMLElement;
      expect(list.getAttribute('role')).toBe('listbox');
      expect(list.getAttribute('aria-label')).toBe('Suggestions');
      const found = groups(el);
      expect(found['Items']).toEqual(['team-portal']);
      expect(found['People and teams']).toEqual(['Team Billing']);
      expect(found['Pages']).toContain('Teams');
      expect(found['Actions']).toContain('New team');
      expect(Object.keys(found)).toEqual(['Items', 'People and teams', 'Pages', 'Actions']);
      expect(text(el.querySelector('app-combobox [aria-live=polite]'))).toMatch(/^1 item, 1 team, \d pages?, 1 action found$/);
      key(input, 'ArrowDown');
      key(input, 'ArrowDown');
      await settled(fixture);
      const active = el.querySelector(`#${input.getAttribute('aria-activedescendant')}`);
      expect(text(active)).toBe('Team Billing, Team');
      key(input, 'Enter');
      await settled(fixture);
      expect(router.url).toBe('/teams/t-0');
    } finally {
      el.remove();
    }
  });

  it('opens the one exact match on Enter: an item by its whole name', async () => {
    const api = new PaletteApi();
    api.page = cis(['billing', 'billing-db']);
    const { el, fixture, router } = await open(api);
    try {
      const input = await type(el, fixture, 'Billing');
      expect(text(el.querySelector('app-combobox [aria-live=polite]'))).toBe('2 items found. Enter opens billing');
      expect(el.querySelectorAll('.c-combobox__enter').length).toBe(1);
      key(input, 'Enter');
      await settled(fixture);
      expect(router.url).toBe('/cis/id-0');
    } finally {
      el.remove();
    }
  });

  it('opens a page by its exact name, and leaves two exact matches to the item list', async () => {
    const api = new PaletteApi();
    const { el, fixture, router } = await open(api, ['risk-manager']);
    try {
      const input = await type(el, fixture, 'rights');
      expect(groups(el)['Pages']).toEqual(['Rights']);
      key(input, 'Enter');
      await settled(fixture);
      expect(router.url).toBe('/rights');
    } finally {
      el.remove();
    }
    TestBed.resetTestingModule();
    const api2 = new PaletteApi();
    api2.page = cis(['patches']);
    const again = await open(api2, ['product-owner']);
    try {
      const input = await type(again.el, again.fixture, 'patches');
      expect(groups(again.el)['Pages']).toEqual(['Patches']);
      key(input, 'Enter');
      await settled(again.fixture);
      expect(again.router.url).toBe('/?in=everywhere&q=patches');
    } finally {
      again.el.remove();
    }
  });

  it('offers a CVE id first, and the vulnerabilities that start with it, and asks no person or team', async () => {
    const api = new PaletteApi();
    api.people = ['Should not show'];
    const { el, fixture, router } = await open(api);
    try {
      const input = await type(el, fixture, 'cve-2021-44228');
      expect(cveCalls).toEqual(['cve-2021-44228']);
      const found = groups(el);
      expect(found['Vulnerabilities']).toEqual(['CVE-2021-44228', 'CVE-2021-45046']);
      expect(found['People and teams']).toBeUndefined();
      key(input, 'Enter');
      await settled(fixture);
      expect(router.url).toBe('/vulnerabilities/CVE-2021-44228');
    } finally {
      el.remove();
    }
  });

  it('shows no page or action for the reader that the rights do not allow', async () => {
    const api = new PaletteApi();
    const { el, fixture } = await open(api, ['risk-manager']);
    try {
      await type(el, fixture, 'import');
      expect(groups(el)['Actions']).toBeUndefined();
      expect(groups(el)['Pages'] ?? []).not.toContain('Import');
    } finally {
      el.remove();
    }
  });

  it('asks each kind once per pause in typing, and drops an answer that comes after a newer one', async () => {
    const calls: string[] = [];
    let late: ((page: TeamPage) => void) | undefined;
    class CountingApi extends FakeApi {
      override listCis(query: unknown): Promise<CiPage> {
        calls.push(`cis:${(query as { q: string }).q}`);
        return Promise.resolve(cis([]));
      }
      listPeople(query: { q?: string }): Promise<PersonPage> {
        calls.push(`people:${query.q}`);
        return Promise.resolve({ items: [], total: 0, limit: 3, offset: 0 });
      }
      listTeams(query: { q?: string }): Promise<TeamPage> {
        calls.push(`teams:${query.q}`);
        // The first answer for the teams is slow: it comes after the answer for the next words.
        return late === undefined ? new Promise<TeamPage>((done) => (late = done)) : Promise.resolve(team('Team Bill'));
      }
    }
    const team = (name: string): TeamPage => ({ items: [{ id: `t-${name}`, name }] as never, total: 1, limit: 3, offset: 0 });
    const api = new CountingApi();
    const { el, fixture } = await open(api);
    try {
      const input = el.querySelector('#c-find') as HTMLInputElement;
      input.focus();
      key(input, 'b');
      await settled(fixture);
      // Three keys in a row: one request of each kind, for the last words.
      for (const words of ['b', 'bi', 'bil']) {
        input.value = words;
        input.dispatchEvent(new Event('input'));
      }
      await wait(260);
      await settled(fixture);
      expect(calls).toEqual(['cis:bil', 'people:bil', 'teams:bil']);
      // The words change while the teams of "bil" are still on their way.
      input.value = 'bill';
      input.dispatchEvent(new Event('input'));
      await wait(260);
      await settled(fixture);
      expect(calls.slice(3)).toEqual(['cis:bill', 'people:bill', 'teams:bill']);
      expect(groups(el)['People and teams']).toEqual(['Team Bill']);
      late!(team('Old team'));
      await wait(0);
      await settled(fixture);
      expect(groups(el)['People and teams']).toEqual(['Team Bill']);
    } finally {
      el.remove();
    }
  });

  it('leaves Ctrl+K to a text field on a Mac (it deletes to the end of the line there); Cmd+K still goes to the field', async () => {
    const agent = vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue('Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0)');
    const api = new PaletteApi();
    const { el } = await open(api);
    try {
      const input = el.querySelector('#c-find') as HTMLInputElement;
      const main = el.querySelector('main') as HTMLElement;
      const field = document.createElement('textarea');
      main.appendChild(field);
      field.focus();
      expect(key(field, 'k', { ctrlKey: true }).defaultPrevented).toBe(false);
      expect(document.activeElement).toBe(field);
      expect(key(field, 'k', { metaKey: true }).defaultPrevented).toBe(true);
      expect(document.activeElement).toBe(input);
      // Out of a text field, Ctrl+K goes to "Find an item" on a Mac too.
      main.focus();
      expect(key(main, 'k', { ctrlKey: true }).defaultPrevented).toBe(true);
      expect(document.activeElement).toBe(input);
    } finally {
      agent.mockRestore();
      el.remove();
    }
  });

  it('puts the focus on "Find an item" with Ctrl+K and Cmd+K, from a field too', async () => {
    const api = new PaletteApi();
    const { el } = await open(api);
    try {
      const input = el.querySelector('#c-find') as HTMLInputElement;
      expect(input.getAttribute('aria-keyshortcuts')).toBe('Control+K Meta+K');
      const main = el.querySelector('main') as HTMLElement;
      main.focus();
      expect(key(main, 'k', { ctrlKey: true }).defaultPrevented).toBe(true);
      expect(document.activeElement).toBe(input);
      const field = document.createElement('input');
      main.appendChild(field);
      field.focus();
      expect(key(field, 'K', { metaKey: true }).defaultPrevented).toBe(true);
      expect(document.activeElement).toBe(input);
      // Without a modifier, "k" is typed.
      field.focus();
      expect(key(field, 'k').defaultPrevented).toBe(false);
      expect(document.activeElement).toBe(field);
    } finally {
      el.remove();
    }
  });
});
