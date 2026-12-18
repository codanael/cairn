import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { MarkRead, Marked, Me, Notification, NotificationPage, UnreadCount } from './api';
import { App } from './app';
import { routes } from './app.routes';
import { Auth, WRITER_ROLES } from './auth';
import { BELL_MS, Bell, UNREAD_COUNT } from './bell';
import { BellButton } from './bell-button';
import { InboxApi, InboxQuery } from './inbox-api';
import { NOT_IN_NAV } from './nav-items';
import { itemName, notificationSource, notificationText } from './notification-text';
import { BellPanel } from './notifications-panel';
import { FakeApi, providers, settled } from './testing';

// Phase 7 step 7 (ADR 0073): the bell of the top bar, its panel and the page "Notifications".

function line(extra: Partial<Notification> = {}, params: Notification['params'] = {}): Notification {
  return {
    id: 1,
    kind: 'trigger',
    created_at: '2026-12-17T10:00:00Z',
    read_at: null,
    organization: { id: 'org-a', name: 'Alpha Retail' },
    ci_id: 'ci-1',
    item_count: 1,
    change_set_id: 7,
    params: { trigger: 'my-items', trigger_name: 'My items', types: ['ci.lifecycle_changed'], actor: 'ana', item: { name: 'pay-api', class: 'application' }, lifecycle: { from: 'active', to: 'retired' }, ...params },
    ...extra,
  };
}

function fakeAuth(mode: 'open' | 'oidc') {
  const user = signal<Me | null>(mode === 'oidc' ? { auth_mode: 'oidc', subject: 's-1', preferred_username: 'ana', name: 'Ana Example', roles: ['rssi'] } : null);
  return {
    mode: signal(mode),
    status: signal('ready'),
    user,
    error: signal<string | null>(null),
    canWrite: computed(() => user()?.roles.some((r) => WRITER_ROLES.includes(r)) ?? false),
    displayName: computed(() => user()?.name ?? ''),
    signOut: vi.fn(),
    signInAgain: vi.fn(),
  };
}

class FakeInbox {
  items: Notification[] = [line(), line({ id: 2, ci_id: null, item_count: 500, read_at: '2026-12-17T11:00:00Z' }, { item: null, actor: 'bulk' })];
  queries: InboxQuery[] = [];
  marks: MarkRead[] = [];

  list(query: InboxQuery): Promise<NotificationPage> {
    this.queries.push(query);
    const items = query.unread ? this.items.filter((n) => !n.read_at) : this.items;
    return Promise.resolve({ limit: query.limit ?? 20, offset: query.offset ?? 0, more: false, unread: this.items.filter((n) => !n.read_at).length, items });
  }
  markRead(body: MarkRead): Promise<Marked> {
    this.marks.push(body);
    const before = this.items.filter((n) => !n.read_at).length;
    this.items = this.items.map((n) => (body.all || body.ids?.includes(n.id) ? { ...n, read_at: n.read_at ?? '2026-12-17T12:00:00Z' } : n));
    const after = this.items.filter((n) => !n.read_at).length;
    return Promise.resolve({ marked: before - after, unread: after });
  }
}

/** `GET /notifications/unread-count`, counted. */
function counter(answer: UnreadCount) {
  const calls: number[] = [];
  return { calls, ask: () => (calls.push(1), Promise.resolve(answer)) };
}

const wait = (ms: number) => new Promise((done) => setTimeout(done, ms));

describe('the sentences of the notifications', () => {
  it('say what happened to one item or to many, and by whom', () => {
    expect(itemName(line())).toBe('pay-api');
    expect(notificationText(line())).toBe('is now retired by ana');
    expect(notificationSource(line())).toBe('My items');
    const bulk = line({ item_count: 500, ci_id: null }, { item: null, actor: 'bulk' });
    expect(itemName(bulk)).toBeNull();
    const due = line({ kind: 'date_alert' }, { alert: 'eos', alert_name: 'End of support', field_label: 'End of support', date: '2027-01-11', days_left: 25, days: [30] });
    expect(notificationText(due)).toBe('reaches its end of support on 2027-01-11, in 25 days');
    expect(notificationText({ ...due, item_count: 12 })).toBe('12 items reach their end of support within 30 days');
    expect(notificationText({ ...due, item_count: 12, params: { ...due.params, days: [0] } })).toBe('12 items reach their end of support today');
    expect(notificationText({ ...due, item_count: 12, params: { ...due.params, days: [1] } })).toBe('12 items reach their end of support within 1 day');
    expect(notificationText(line({}, { types: ['date.approaching'], actor: 'notify.date_alerts' }))).not.toContain(' by ');
    expect(notificationSource(due)).toBe('End of support');
    expect(notificationText(bulk)).toBe('500 items are now retired by bulk');
    expect(notificationText(line({}, { types: ['ci.updated', 'ci.deleted'], lifecycle: null }))).toBe('was deleted by ana');
    expect(notificationText(line({ item_count: 3 }, { types: ['ci.created'], actor: null }))).toBe('3 items were created');
    expect(notificationText(line({}, { types: ['ci.moved'], lifecycle: null }))).toBe('was moved to Alpha Retail by ana');
    expect(notificationText(line({ item_count: 2 }, { types: ['ci.moved'], lifecycle: null }))).toBe('2 items were moved to Alpha Retail by ana');
    expect(notificationText(line({ organization: { id: 'org-a', name: null } }, { types: ['ci.moved'], lifecycle: null }))).toBe('was moved here by ana');
    expect(notificationText(line({}, { types: ['ci.moved_out'], lifecycle: null }))).toBe('was moved to another organization by ana');
    expect(notificationSource(line({}, { trigger_name: null }))).toBe('my-items');
  });
});

describe('the bell', () => {
  afterEach(() => vi.useRealTimers());

  function bell(mode: 'open' | 'oidc', answer: UnreadCount) {
    const count = counter(answer);
    const auth = fakeAuth(mode);
    TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: Auth, useValue: auth }, { provide: UNREAD_COUNT, useValue: count.ask }] });
    return { bell: TestBed.inject(Bell), count, auth };
  }

  it('asks nothing and shows nothing with sign-in off', async () => {
    const { bell: b, count } = bell('open', { person: true, unread: 3 });
    TestBed.tick();
    await wait(0);
    expect(count.calls.length).toBe(0);
    expect(b.unread()).toBeNull();
  });

  it('asks at once, then once a minute, and not while the tab is hidden', async () => {
    vi.useFakeTimers();
    const { bell: b, count } = bell('oidc', { person: true, unread: 3 });
    TestBed.tick();
    await vi.advanceTimersByTimeAsync(0);
    expect(b.unread()).toBe(3);
    expect(count.calls.length).toBe(1);
    await vi.advanceTimersByTimeAsync(BELL_MS);
    expect(count.calls.length).toBe(2);
    const hidden = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
    document.dispatchEvent(new Event('visibilitychange'));
    await vi.advanceTimersByTimeAsync(3 * BELL_MS);
    expect(count.calls.length).toBe(2);
    hidden.mockReturnValue('visible');
    document.dispatchEvent(new Event('visibilitychange'));
    await vi.advanceTimersByTimeAsync(0);
    expect(count.calls.length).toBe(3);
    hidden.mockRestore();
  });

  it('shows nothing and stops asking for a sign-in that no person of Cairn has', async () => {
    vi.useFakeTimers();
    const { bell: b, count } = bell('oidc', { person: false, unread: 0 });
    TestBed.tick();
    await vi.advanceTimersByTimeAsync(0);
    await vi.advanceTimersByTimeAsync(3 * BELL_MS);
    expect(b.unread()).toBeNull();
    expect(count.calls.length).toBe(1);
  });

  it('is a button with the count, named with it, and opens its panel', async () => {
    const count = counter({ person: true, unread: 2 });
    TestBed.configureTestingModule({
      providers: [...providers(new FakeApi()), { provide: Auth, useValue: fakeAuth('oidc') }, { provide: UNREAD_COUNT, useValue: count.ask }, { provide: InboxApi, useValue: new FakeInbox() }],
    });
    const fixture = TestBed.createComponent(BellButton);
    await settled(fixture);
    await wait(0);
    await settled(fixture);
    const el = fixture.nativeElement as HTMLElement;
    const button = el.querySelector<HTMLButtonElement>('button[data-tool=bell]')!;
    expect(button.getAttribute('aria-label')).toBe('Notifications, 2 unread');
    expect(button.textContent?.trim()).toBe('2');
    expect(button.getAttribute('aria-expanded')).toBe('false');
    fixture.componentRef.setInput('open', true);
    await settled(fixture);
    await wait(0);
    await settled(fixture);
    expect(el.querySelector('#c-bell')?.textContent).toContain('pay-api');
  });

  it('is not in the top bar with sign-in off', async () => {
    const count = counter({ person: true, unread: 2 });
    TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: UNREAD_COUNT, useValue: count.ask }] });
    const fixture = TestBed.createComponent(App);
    await TestBed.inject(Router).navigateByUrl('/jobs');
    await settled(fixture);
    await wait(50);
    await settled(fixture);
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('header [data-tool=bell]')).toBeNull();
    expect(el.querySelector('app-bell')).toBeNull();
    expect(count.calls.length).toBe(0);
  });
});

describe('the panel of the bell', () => {
  it('shows the latest lines, the unread first marked, and marks all read', async () => {
    const inbox = new FakeInbox();
    const count = counter({ person: true, unread: 0 });
    TestBed.configureTestingModule({
      providers: [...providers(new FakeApi()), { provide: Auth, useValue: fakeAuth('oidc') }, { provide: UNREAD_COUNT, useValue: count.ask }, { provide: InboxApi, useValue: inbox }],
    });
    const fixture = TestBed.createComponent(BellPanel);
    await settled(fixture);
    const el = fixture.nativeElement as HTMLElement;
    const items = [...el.querySelectorAll('li')].map((li) => li.textContent!.replace(/\s+/g, ' ').trim());
    expect(items[0]).toContain('Unread. pay-api is now retired by ana.');
    expect(items[0]).toContain('My items · Alpha Retail · 2026-12-17 10:00 UTC');
    expect(items[1]).toContain('500 items are now retired by bulk.');
    expect(items[1]).not.toContain('Unread.');
    expect(el.querySelector('li a')?.getAttribute('href')).toBe('/cis/ci-1');
    expect(el.textContent).toContain('1 unread');
    [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Mark all as read')!.click();
    await settled(fixture);
    expect(inbox.marks).toEqual([{ all: true }]);
    expect(el.textContent).toContain('0 unread');
    expect(el.querySelector('a[href="/notifications"]')?.textContent).toContain('All notifications');
  });
});

describe('the page Notifications', () => {
  async function render(url = '/notifications') {
    const inbox = new FakeInbox();
    TestBed.configureTestingModule({
      providers: [...providers(new FakeApi()), { provide: Auth, useValue: fakeAuth('oidc') }, { provide: UNREAD_COUNT, useValue: counter({ person: true, unread: 1 }).ask }, { provide: InboxApi, useValue: inbox }],
    });
    const harness = await RouterTestingHarness.create(url);
    await settled(harness.fixture);
    return { harness, inbox, el: harness.routeNativeElement as HTMLElement };
  }

  it('lists the lines, marks one read, and keeps only the unread ones with the filter', async () => {
    const { harness, inbox, el } = await render();
    expect(el.querySelector('h1')?.textContent).toContain('Notifications');
    const rows = [...el.querySelectorAll('#inbox tbody tr')].map((r) => r.textContent!.replace(/\s+/g, ' '));
    expect(rows[0]).toContain('pay-api is now retired by ana');
    expect(rows[1]).toContain('500 items are now retired by bulk');
    expect(rows[1]).toContain('Read');
    el.querySelector<HTMLButtonElement>('#inbox tbody button')!.click();
    await settled(harness.fixture);
    expect(inbox.marks).toEqual([{ ids: [1] }]);
    expect(el.querySelector('[role=status]')?.textContent).toContain('The notification is read.');
    await harness.navigateByUrl('/notifications?unread=1');
    await settled(harness.fixture);
    expect(inbox.queries.at(-1)).toEqual({ limit: 50, offset: 0, unread: true });
    expect(el.querySelector<HTMLInputElement>('#inbox-unread')!.checked).toBe(true);
    expect(el.textContent).toContain('No unread notification.');
  });

  it('is a lazy page, opened from the bell, not a link of the navigation', () => {
    const route = routes.find((r) => r.path === 'notifications');
    expect(route?.loadComponent).toBeDefined();
    expect(route?.component).toBeUndefined();
    expect(route?.title).toBe('Notifications · Cairn');
    expect(NOT_IN_NAV).toContain('notifications');
  });
});
