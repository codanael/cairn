import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { Me, NotificationChannels, NotificationSettings, NotificationSettingsIn, TestEmail } from './api';
import { AREA_ITEMS } from './admin-items';
import { ApiError } from './api.service';
import { routes } from './app.routes';
import { Auth, WRITER_ROLES } from './auth';
import { NAV_ITEMS } from './nav-items';
import { NotificationSettingsApi } from './notification-settings-api';
import { emailChannelText, webhookChannelText } from './notification-settings';
import { FakeApi, providers, settled } from './testing';

// Phase 7 step 8 (ADR 0074): the page "Notification settings".

function fakeAuth(roles: string[]) {
  const user = signal<Me | null>({ auth_mode: 'oidc', subject: 's-1', preferred_username: 'ana', name: 'Ana Example', roles });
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

const CHANNELS: NotificationChannels = {
  email: { set_up: true, host: 'smtp.corp.example', port: 587, tls: 'starttls', sender: 'cairn@corp.example', sign_in: true },
  webhooks: { on: true, allowed_hosts: ['hooks.corp.example'], allowed_ports: [443, 8443] },
  public_url: 'https://cairn.corp.example',
};

class FakeSettingsApi {
  settings: NotificationSettings = { person: true, address: true, email_set_up: true, email_mentions: true, email_my_items: false, email_alerts: true, language: 'en' };
  saves: NotificationSettingsIn[] = [];
  tests = 0;
  testError: ApiError | null = null;
  channelCalls = 0;

  mine(): Promise<NotificationSettings> {
    return Promise.resolve(this.settings);
  }
  save(body: NotificationSettingsIn): Promise<NotificationSettings> {
    this.saves.push(body);
    this.settings = { ...this.settings, ...body };
    return Promise.resolve(this.settings);
  }
  channels(): Promise<NotificationChannels> {
    this.channelCalls += 1;
    return Promise.resolve(CHANNELS);
  }
  testMail(): Promise<TestEmail> {
    this.tests += 1;
    return this.testError ? Promise.reject(this.testError) : Promise.resolve({ id: 1, state: 'queued', created_at: '2026-12-17T10:00:00Z' });
  }
}

async function render(roles: string[], api = new FakeSettingsApi()) {
  TestBed.configureTestingModule({
    providers: [...providers(new FakeApi()), { provide: Auth, useValue: fakeAuth(roles) }, { provide: NotificationSettingsApi, useValue: api }],
  });
  const harness = await RouterTestingHarness.create('/notification-settings');
  await settled(harness.fixture);
  return { harness, api, el: harness.routeNativeElement as HTMLElement };
}

describe('the page Notification settings', () => {
  it('saves the email settings of a reader, and shows no channel to a reader', async () => {
    const { harness, api, el } = await render(['rssi']);
    expect(el.querySelector('h1')?.textContent).toContain('Notification settings');
    expect(el.querySelector('#email-off')).toBeNull();
    expect(el.querySelector<HTMLInputElement>('#email-mentions')!.checked).toBe(true);
    expect(el.querySelector<HTMLInputElement>('#email-my-items')!.checked).toBe(false);
    el.querySelector<HTMLInputElement>('#email-alerts')!.click();
    el.querySelector<HTMLInputElement>('#email-language-fr')!.click();
    el.querySelector<HTMLButtonElement>('#email-save')!.click();
    await settled(harness.fixture);
    expect(api.saves).toEqual([{ email_mentions: true, email_my_items: false, email_alerts: false, language: 'fr' }]);
    expect(el.querySelector('[role=status]')?.textContent).toContain('Your settings are saved.');
    expect(el.querySelector('#channels')).toBeNull();
    expect(api.channelCalls).toBe(0);
  });

  it('says that email is not set up, and that Cairn has no address', async () => {
    const api = new FakeSettingsApi();
    api.settings = { ...api.settings, email_set_up: false, address: false };
    const { el } = await render(['rssi'], api);
    expect(el.querySelector('#email-off')?.textContent).toContain('Email is not set up');
    expect(el.querySelector('#email-no-address')?.textContent).toContain('Cairn has no email address for you');
  });

  it('says so to a sign-in with no person, with nothing to save', async () => {
    const api = new FakeSettingsApi();
    api.settings = { ...api.settings, person: false, address: false };
    const { el } = await render(['rssi'], api);
    expect(el.querySelector('#email-no-person')?.textContent).toContain('not linked to a person');
    expect(el.querySelector('#email-settings')).toBeNull();
  });

  it('shows the channels to an administrator and sends a test email', async () => {
    const api = new FakeSettingsApi();
    const { harness, el } = await render(['admin'], api);
    expect(el.querySelector('#channel-email')?.textContent).toContain('smtp.corp.example:587, STARTTLS, with a sign-in, from cairn@corp.example');
    expect(el.querySelector('#channel-webhooks')?.textContent).toContain('hooks.corp.example (ports 443, 8443)');
    expect(el.querySelector('#channel-links')?.textContent).toContain('https://cairn.corp.example');
    el.querySelector<HTMLButtonElement>('#email-test')!.click();
    await settled(harness.fixture);
    expect(api.tests).toBe(1);
    expect(el.querySelector('#channels [role=status]')?.textContent).toContain('A test email is on its way');
    api.testError = new ApiError(409, 'conflict', { detail: 'Cairn has no email address for you: add one to your person' });
    el.querySelector<HTMLButtonElement>('#email-test')!.click();
    await settled(harness.fixture);
    expect(el.querySelector('#channels [role=alert]')?.textContent).toContain('Cairn has no email address for you');
  });

  it('words the channels that are off', () => {
    expect(emailChannelText({ set_up: false, host: null, port: null, tls: null, sender: null, sign_in: false })).toContain('Not set up');
    expect(webhookChannelText({ on: false, allowed_hosts: [], allowed_ports: [443] })).toContain('Off');
  });

  it('is a lazy page in the Administration area, reached by everyone from the bell', () => {
    const route = routes.find((r) => r.path === 'notification-settings');
    expect(route?.loadComponent).toBeDefined();
    expect(route?.component).toBeUndefined();
    expect(route?.title).toBe('Notification settings · Cairn');
    expect(NAV_ITEMS.find((i) => i.route === 'notification-settings')?.group).toBe('Administration');
    expect(AREA_ITEMS.find((i) => i.route === 'notification-settings')?.group).toBe('System');
  });
});
