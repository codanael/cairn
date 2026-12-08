import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Title } from '@angular/platform-browser';
import { TitleStrategy } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { Me } from './api';
import { App } from './app';
import { Auth, AuthStatus, WRITER_ROLES } from './auth';
import { FakeApi, ci, providers, settled } from './testing';
import { CairnTitleStrategy } from './title';

/** An Auth stand-in with the state of a signed-in user. */
function fakeAuth(roles: string[] | null, status: AuthStatus = 'ready') {
  const user = signal<Me | null>(
    roles === null ? null : { auth_mode: 'oidc', subject: 's-1', preferred_username: 'ana', name: 'Ana Example', roles },
  );
  return {
    mode: signal(roles === null ? 'open' : 'oidc'),
    status: signal(status),
    user,
    error: signal<string | null>('Cairn did not accept your sign-in.'),
    canWrite: computed(() => roles === null || roles.some((r) => WRITER_ROLES.includes(r))),
    displayName: computed(() => user()?.name ?? ''),
    signOut: vi.fn(),
    signInAgain: vi.fn(),
  };
}

function setUp(auth: ReturnType<typeof fakeAuth>, api = new FakeApi()) {
  TestBed.configureTestingModule({ providers: [...providers(api), { provide: Auth, useValue: auth }] });
}

function text(el: Element | null): string {
  return (el?.textContent ?? '').replace(/\s+/g, ' ');
}

describe('sign-in in the page', () => {
  it('shows the user name, roles and a Sign out action in the header', async () => {
    const auth = fakeAuth(['product-owner', 'rssi']);
    setUp(auth);
    const fixture = TestBed.createComponent(App);
    await settled(fixture);
    const header = (fixture.nativeElement as HTMLElement).querySelector('header');
    expect(text(header)).toContain('Ana Example');
    expect(text(header)).toContain('product-owner, rssi');
    const signOut = Array.from(header?.querySelectorAll('button') ?? []).find((b) => b.textContent?.trim() === 'Sign out');
    signOut?.click();
    expect(auth.signOut).toHaveBeenCalled();
  });

  it('shows no user and no Sign out with sign-in off', async () => {
    setUp(fakeAuth(null));
    const fixture = TestBed.createComponent(App);
    await settled(fixture);
    expect(text(fixture.nativeElement as HTMLElement)).not.toContain('Sign out');
    expect((fixture.nativeElement as HTMLElement).querySelector('nav')).not.toBeNull();
  });

  it('shows a plain page to a user with no role, without the navigation', async () => {
    setUp(fakeAuth([], 'no-role'));
    const fixture = TestBed.createComponent(App);
    await settled(fixture);
    const page = fixture.nativeElement as HTMLElement;
    expect(page.querySelector('h1')?.textContent).toBe('You have no role in Cairn');
    expect(page.querySelector('nav')).toBeNull();
    expect(page.querySelector('router-outlet')).toBeNull();
    expect(text(page)).toContain('Sign out');
  });

  it('offers to sign in again on the signed-out and error pages', async () => {
    const auth = fakeAuth(null, 'signed-out');
    setUp(auth);
    const fixture = TestBed.createComponent(App);
    await settled(fixture);
    const page = fixture.nativeElement as HTMLElement;
    expect(page.querySelector('h1')?.textContent).toBe('You are signed out');
    page.querySelector<HTMLButtonElement>('main button')?.click();
    expect(auth.signInAgain).toHaveBeenCalled();
    auth.status.set('error');
    await settled(fixture);
    expect(page.querySelector('[role=alert]')?.textContent).toContain('did not accept');
  });

  it('gives the sign-in pages their own title', async () => {
    const auth = fakeAuth([], 'no-role');
    setUp(auth);
    const fixture = TestBed.createComponent(App);
    await settled(fixture);
    const title = TestBed.inject(Title);
    expect(title.getTitle()).toBe('No access · Cairn');
    auth.status.set('error');
    await settled(fixture);
    expect(title.getTitle()).toBe('Sign-in failed · Cairn');
    auth.status.set('signed-out');
    await settled(fixture);
    expect(title.getTitle()).toBe('Signed out · Cairn');
  });

  it('keeps the sign-in title over the route title, and has routes for the callback and signed-out pages', async () => {
    const auth = fakeAuth([], 'no-role');
    setUp(auth);
    TestBed.configureTestingModule({ providers: [{ provide: TitleStrategy, useExisting: CairnTitleStrategy }] });
    const harness = await RouterTestingHarness.create('/');
    await settled(harness.fixture);
    const title = TestBed.inject(Title);
    expect(title.getTitle()).toBe('No access · Cairn');
    auth.status.set('ready');
    await harness.navigateByUrl('/signed-in');
    expect(title.getTitle()).toBe('Signing in · Cairn');
    await harness.navigateByUrl('/signed-out');
    expect(title.getTitle()).toBe('Signed out · Cairn');
    await harness.navigateByUrl('/jobs');
    expect(title.getTitle()).toBe('Jobs · Cairn');
  });

  it('hides the write actions of the list and the detail page from a reader', async () => {
    setUp(fakeAuth(['risk-manager']));
    const list = await RouterTestingHarness.create('/');
    await settled(list.fixture);
    const listText = text(list.routeNativeElement);
    expect(listText).not.toContain('New configuration item');
    expect(listText).not.toContain('Import from a CSV file');
    await list.navigateByUrl('/cis/1');
    await settled(list.fixture);
    const detail = list.routeNativeElement as HTMLElement;
    expect(detail.querySelector('h1')?.textContent).toBe('demo-app-billing');
    expect(Array.from(detail.querySelectorAll('a')).some((a) => a.textContent?.trim() === 'Edit')).toBe(false);
    expect(Array.from(detail.querySelectorAll('button')).some((b) => b.textContent?.trim() === 'Delete')).toBe(false);
  });

  it('shows the write actions to a writer, without asking for a name', async () => {
    const api = new FakeApi();
    api.ci = ci('1', 'demo-app-billing', 'application');
    setUp(fakeAuth(['product-owner']), api);
    const harness = await RouterTestingHarness.create('/');
    await settled(harness.fixture);
    expect(text(harness.routeNativeElement)).toContain('New configuration item');
    await harness.navigateByUrl('/cis/new');
    await settled(harness.fixture);
    const form = harness.routeNativeElement as HTMLElement;
    expect(form.querySelector('h1')?.textContent).toBe('New configuration item');
    expect(text(form)).not.toContain('Your name');
    expect(text(form)).toContain('Reason');
  });

  it('sends a reader who opens a write page to the list', async () => {
    setUp(fakeAuth(['it-manager']));
    const harness = await RouterTestingHarness.create('/cis/new');
    await settled(harness.fixture);
    expect((harness.routeNativeElement as HTMLElement).querySelector('h1')?.textContent).toBe('Configuration items');
  });
});
