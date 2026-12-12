import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { CiPage, Me } from './api';
import { App } from './app';
import { Auth, AuthStatus, WRITER_ROLES } from './auth';
import { FakeApi, providers, settled } from './testing';
import { MAX_SUGGESTIONS } from './ui/combobox';
import { PREFS_KEY } from './ui/prefs';
import { pastDateUrl } from './ui/top-bar-panels';

// UI overhaul step 9: the functions of the top bar (suggestions, the Display menu, the "/" key, the past date).

function fakeAuth(status: AuthStatus = 'ready') {
  const user = signal<Me | null>({ auth_mode: 'oidc', subject: 's-1', preferred_username: 'ana', name: 'Ana Example', roles: ['admin'] });
  return {
    mode: signal('oidc'),
    status: signal(status),
    user,
    error: signal<string | null>(null),
    canWrite: computed(() => user()?.roles.some((r) => WRITER_ROLES.includes(r)) ?? false),
    displayName: computed(() => user()?.name ?? ''),
    signOut: vi.fn(),
    signInAgain: vi.fn(),
  };
}

async function open(api = new FakeApi(), url = '/jobs') {
  TestBed.configureTestingModule({ providers: [...providers(api), { provide: Auth, useValue: fakeAuth() }] });
  const fixture = TestBed.createComponent(App);
  const router = TestBed.inject(Router);
  await router.navigateByUrl(url);
  await settled(fixture);
  const el = fixture.nativeElement as HTMLElement;
  document.body.appendChild(el);
  return { fixture, router, el, api };
}

function text(el: Element | null): string {
  return (el?.textContent ?? '').replace(/\s+/g, ' ').trim();
}

function button(el: HTMLElement, name: string): HTMLButtonElement {
  return Array.from(el.querySelectorAll('header button')).find((b) => text(b) === name) as HTMLButtonElement;
}

function label(el: HTMLElement, name: string): HTMLInputElement {
  const found = Array.from(el.querySelectorAll('header label')).find((l) => text(l) === name);
  return found?.querySelector('input') as HTMLInputElement;
}

function key(target: EventTarget, k: string): KeyboardEvent {
  const e = new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true });
  target.dispatchEvent(e);
  return e;
}

const wait = (ms: number) => new Promise((done) => setTimeout(done, ms));

function page(names: string[]): CiPage {
  return { items: names.map((name, i) => ({ id: `id-${i}`, name, class: 'server', lifecycle: 'in_service', created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z' })) as never, total: names.length, limit: MAX_SUGGESTIONS, offset: 0 };
}

afterEach(() => {
  localStorage.clear();
  document.documentElement.setAttribute('data-theme', 'light');
});

describe('the top bar', () => {
  it('lists items by name under "Find an item", chosen with the keyboard', async () => {
    const api = new FakeApi();
    api.page = page(['db-01', 'db-02']);
    const { el, fixture, router } = await open(api);
    try {
      const input = el.querySelector('#c-find') as HTMLInputElement;
      input.focus();
      key(input, 'd'); // the first key loads the suggestions
      input.value = 'db';
      await settled(fixture);
      input.dispatchEvent(new Event('input'));
      await wait(260);
      await settled(fixture);
      expect(api.lastQuery).toEqual({ q: 'db', limit: MAX_SUGGESTIONS });
      expect(input.getAttribute('role')).toBe('combobox');
      expect(input.getAttribute('aria-expanded')).toBe('true');
      const list = el.querySelector(`#${input.getAttribute('aria-controls')}`) as HTMLElement;
      expect(list.getAttribute('role')).toBe('listbox');
      expect(Array.from(list.querySelectorAll('[role=option]')).map((o) => text(o.querySelector('.c-combobox__name')))).toEqual(['db-01', 'db-02']);
      key(input, 'ArrowDown');
      key(input, 'ArrowDown');
      await settled(fixture);
      expect(input.getAttribute('aria-activedescendant')).toBe(list.querySelectorAll('[role=option]')[1].id);
      expect(list.querySelectorAll('[aria-selected=true]').length).toBe(1);
      key(input, 'Enter');
      await settled(fixture);
      expect(router.url).toBe('/cis/id-1');
      expect(input.value).toBe('');
      expect(input.getAttribute('aria-expanded')).toBe('false');
    } finally {
      el.remove();
    }
  });

  it('opens the item list searched everywhere on Enter without a chosen suggestion, and Escape closes the list', async () => {
    const api = new FakeApi();
    api.page = page(['billing-db']);
    const { el, fixture, router } = await open(api);
    try {
      const input = el.querySelector('#c-find') as HTMLInputElement;
      input.focus();
      key(input, 'b');
      input.value = 'billing';
      await settled(fixture);
      input.dispatchEvent(new Event('input'));
      await wait(260);
      await settled(fixture);
      expect(input.getAttribute('aria-expanded')).toBe('true');
      key(input, 'Escape');
      await settled(fixture);
      expect(input.getAttribute('aria-expanded')).toBe('false');
      key(input, 'Enter');
      await settled(fixture);
      expect(router.url).toBe('/?in=everywhere&q=billing');
    } finally {
      el.remove();
    }
  });

  it('says how many items it found, and names each option with a pause between the name and the class', async () => {
    const api = new FakeApi();
    api.page = page(['db-01', 'db-02']);
    const { el, fixture } = await open(api);
    try {
      const input = el.querySelector('#c-find') as HTMLInputElement;
      input.focus();
      key(input, 'd');
      input.value = 'db';
      await settled(fixture);
      input.dispatchEvent(new Event('input'));
      await wait(260);
      await settled(fixture);
      const live = el.querySelector('app-combobox [aria-live=polite]') as HTMLElement;
      expect(live.getAttribute('role')).toBeNull();
      expect(text(live)).toBe('2 items found');
      expect(text(el.querySelector('[role=option]'))).toBe('db-01, Server');
      key(input, 'Escape');
      await settled(fixture);
      expect(text(live)).toBe('');
    } finally {
      el.remove();
    }
  });

  it('opens no list after Enter sent the words to the item list before the suggestions came', async () => {
    const api = new FakeApi();
    api.page = page(['billing-db']);
    const { el, fixture, router } = await open(api);
    try {
      const input = el.querySelector('#c-find') as HTMLInputElement;
      input.focus();
      key(input, 'b');
      input.value = 'billing';
      await settled(fixture);
      input.dispatchEvent(new Event('input'));
      key(input, 'Enter'); // before the wait after the last key
      await wait(260);
      await settled(fixture);
      expect(router.url).toBe('/?in=everywhere&q=billing');
      expect(input.getAttribute('aria-expanded')).toBe('false');
    } finally {
      el.remove();
    }
  });

  it('applies the theme chosen in the Display menu, and keeps it only after a choice', async () => {
    const { el, fixture } = await open();
    try {
      expect(document.documentElement.getAttribute('data-theme')).toBe('light');
      expect(localStorage.length).toBe(0);
      const display = button(el, 'Display');
      expect(display.getAttribute('aria-expanded')).toBe('false');
      display.click();
      await settled(fixture);
      expect(display.getAttribute('aria-expanded')).toBe('true');
      expect(localStorage.length).toBe(0);
      label(el, 'Dark').click();
      await settled(fixture);
      expect(document.documentElement.getAttribute('data-theme')).toBe('dark');
      expect(JSON.parse(localStorage.getItem(PREFS_KEY) ?? '{}').theme).toBe('dark');
      label(el, 'Comfortable rows').click();
      await settled(fixture);
      expect(JSON.parse(localStorage.getItem(PREFS_KEY) ?? '{}').density).toBe('comfortable');
      // Escape closes the menu and puts the focus back on its button.
      key(label(el, 'Light'), 'Escape');
      await settled(fixture);
      expect(display.getAttribute('aria-expanded')).toBe('false');
      expect(document.activeElement).toBe(display);
    } finally {
      el.remove();
    }
  });

  it('follows the operating system with "System"', async () => {
    const saved = window.matchMedia;
    window.matchMedia = ((query: string) => ({ matches: query.includes('dark'), media: query, addEventListener: () => undefined, removeEventListener: () => undefined })) as never;
    localStorage.setItem(PREFS_KEY, JSON.stringify({ theme: 'system' }));
    try {
      const { el } = await open();
      expect(document.documentElement.getAttribute('data-theme')).toBe('dark');
      el.remove();
    } finally {
      window.matchMedia = saved;
    }
  });

  it('puts the focus on "Find an item" with "/" only once the person turned the key on', async () => {
    const { el, fixture } = await open();
    try {
      const input = el.querySelector('#c-find') as HTMLInputElement;
      const main = el.querySelector('main') as HTMLElement;
      main.focus();
      expect(key(main, '/').defaultPrevented).toBe(false);
      expect(document.activeElement).toBe(main);
      button(el, 'Display').click();
      await settled(fixture);
      label(el, 'The / key goes to “Find an item”').click();
      await settled(fixture);
      expect(JSON.parse(localStorage.getItem(PREFS_KEY) ?? '{}').slashKey).toBe(true);
      main.focus();
      expect(key(main, '/').defaultPrevented).toBe(true);
      expect(document.activeElement).toBe(input);
      // In a field, "/" is typed.
      const field = document.createElement('input');
      main.appendChild(field);
      field.focus();
      expect(key(field, '/').defaultPrevented).toBe(false);
      expect(document.activeElement).toBe(field);
    } finally {
      el.remove();
    }
  });

  it('opens Search at the end of a past day', async () => {
    expect(pastDateUrl('2026-01-31')).toBe('/search?query=' + encodeURIComponent('{"v":1,"at":"2026-01-31"}'));
    expect(pastDateUrl('')).toBeNull();
    expect(pastDateUrl('31/01/2026')).toBeNull();
    const { el, fixture, router } = await open();
    try {
      const past = button(el, 'Past date');
      past.click();
      await settled(fixture);
      await wait(0);
      const day = el.querySelector('#c-past-day') as HTMLInputElement;
      expect(document.activeElement).toBe(day);
      day.value = '2026-01-31';
      key(day, 'Enter');
      await settled(fixture);
      expect(decodeURIComponent(router.url)).toBe('/search?query={"v":1,"at":"2026-01-31"}');
      expect(past.getAttribute('aria-expanded')).toBe('false');
    } finally {
      el.remove();
    }
  });

  it('is one stop of the Tab key: "Sign out" first, then Left and Right move between its buttons', async () => {
    const { el, fixture } = await open();
    try {
      const toolbar = el.querySelector('header [role=toolbar]') as HTMLElement;
      const tools = Array.from(toolbar.querySelectorAll('button')).filter((b) => !b.closest('.c-topbar__panel'));
      expect(tools.map((b) => text(b))).toEqual(['Past date', 'Display', 'Sign out']);
      expect(tools.map((b) => b.tabIndex)).toEqual([-1, -1, 0]);
      tools[2].focus();
      key(tools[2], 'ArrowLeft');
      await settled(fixture);
      expect(document.activeElement).toBe(tools[1]);
      expect(tools.map((b) => b.tabIndex)).toEqual([-1, 0, -1]);
      key(tools[1], 'Home');
      expect(document.activeElement).toBe(tools[0]);
      key(tools[0], 'ArrowLeft');
      expect(document.activeElement).toBe(tools[2]);
    } finally {
      el.remove();
    }
  });
});
