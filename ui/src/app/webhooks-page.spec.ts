import { TestBed } from '@angular/core/testing';
import { Delivery, DeliveryPage, NotifyTrigger, OrganizationNode, TriggerIn, TriggerPatch, Webhook, WebhookIn, WebhookList, WebhookPatch } from './api';
import { ApiError } from './api.service';
import { AREA_ITEMS } from './admin-items';
import { routes } from './app.routes';
import { NAV_ITEMS } from './nav-items';
import { DeliveryQuery, NotifyApi } from './notify-api';
import { FakeApi, openForms, providers, settled } from './testing';
import { WebhooksPage, errorLabel, hostOf, webhookProblem, webhookState } from './webhooks-page';

function trigger(extra: Partial<NotifyTrigger> = {}): NotifyTrigger {
  return {
    code: 'tickets',
    name: 'Ticket tool',
    description: null,
    event_types: ['ci.created', 'ci.updated'],
    origins: ['api', 'csv', 'job', 'ui'],
    organization: { id: 'org-a', name: 'Alpha Retail' },
    class_code: null,
    class_label: null,
    condition: null,
    state: 'ok',
    problem: null,
    action: 'webhook',
    webhook: 'tickets',
    enabled: true,
    created_by: 'ada',
    created_at: '2026-12-17T10:00:00Z',
    updated_by: 'ada',
    updated_at: '2026-12-17T10:00:00Z',
    row_version: 1,
    ...extra,
  };
}

function hook(extra: Partial<Webhook> = {}): Webhook {
  return {
    code: 'tickets',
    name: 'Ticket tool',
    url: 'https://hooks.corp.example/in/t0k3n',
    secret_name: 'tickets-secret',
    previous_secret_name: null,
    enabled: true,
    failing_since: null,
    disabled_at: null,
    disabled_reason: null,
    created_by: 'ada',
    created_at: '2026-12-17T10:00:00Z',
    updated_by: 'ada',
    updated_at: '2026-12-17T10:00:00Z',
    row_version: 2,
    triggers: [trigger()],
    deliveries: { queued: 1, sent: 4, failed: 1, last_sent_at: '2026-12-17T10:05:00Z' },
    ...extra,
  };
}

function delivery(id: number, extra: Partial<Delivery> = {}): Delivery {
  return {
    id,
    state: 'sent',
    test: false,
    trigger: 'tickets',
    organization: { id: 'org-a', name: 'Alpha Retail' },
    events: 2,
    event_ids: [1, 2],
    attempts: 1,
    next_attempt_at: null,
    last_status: 204,
    last_error: null,
    created_by: 'notify.pump',
    created_at: '2026-12-17T10:01:00Z',
    updated_at: '2026-12-17T10:01:05Z',
    sent_at: '2026-12-17T10:01:05Z',
    ...extra,
  };
}

class FakeNotify {
  list: WebhookList = { on: true, items: [hook()] };
  page: DeliveryPage = {
    limit: 50,
    offset: 0,
    more: false,
    items: [delivery(7, { state: 'failed', attempts: 8, last_status: 500, last_error: 'status' }), delivery(6)],
  };
  added: WebhookIn[] = [];
  changed: [string, WebhookPatch][] = [];
  triggersChanged: [string, TriggerPatch][] = [];
  triggersAdded: TriggerIn[] = [];
  tested: string[] = [];
  retried: [string, number][] = [];
  asked: DeliveryQuery[] = [];
  failAdd: ApiError | null = null;

  webhooks(): Promise<WebhookList> {
    return Promise.resolve(this.list);
  }
  addWebhook(body: WebhookIn): Promise<Webhook> {
    if (this.failAdd) {
      return Promise.reject(this.failAdd);
    }
    this.added.push(body);
    return Promise.resolve(hook({ code: body.code, name: body.name }));
  }
  updateWebhook(code: string, body: WebhookPatch): Promise<Webhook> {
    this.changed.push([code, body]);
    return Promise.resolve(hook());
  }
  updateTrigger(code: string, body: TriggerPatch): Promise<NotifyTrigger> {
    this.triggersChanged.push([code, body]);
    return Promise.resolve(trigger());
  }
  addTrigger(body: TriggerIn): Promise<NotifyTrigger> {
    this.triggersAdded.push(body);
    return Promise.resolve(trigger());
  }
  removeWebhook(): Promise<void> {
    return Promise.resolve();
  }
  testWebhook(code: string): Promise<Delivery> {
    this.tested.push(code);
    return Promise.resolve(delivery(8, { test: true, state: 'queued', attempts: 0 }));
  }
  deliveries(code: string, query: DeliveryQuery): Promise<DeliveryPage> {
    void code;
    this.asked.push(query);
    return Promise.resolve(this.page);
  }
  retry(code: string, id: number): Promise<Delivery> {
    this.retried.push([code, id]);
    return Promise.resolve(delivery(id, { state: 'queued', attempts: 0 }));
  }
}

class FakeParties extends FakeApi {
  organizationTree(): Promise<OrganizationNode[]> {
    const node = (id: string, name: string, depth: number) => ({ id, name, depth, active: true }) as OrganizationNode;
    return Promise.resolve([node('org-g', 'Omega Group', 0), node('org-a', 'Alpha Retail', 1)]);
  }
}

async function render(fake = new FakeNotify()) {
  TestBed.configureTestingModule({ providers: [...providers(new FakeParties()), { provide: NotifyApi, useValue: fake }] });
  const fixture = TestBed.createComponent(WebhooksPage);
  await settled(fixture);
  return { fixture, fake, el: fixture.nativeElement as HTMLElement };
}

function type(el: HTMLElement, selector: string, value: string): void {
  const input = el.querySelector<HTMLInputElement>(selector)!;
  input.value = value;
  input.dispatchEvent(new Event('input'));
}

describe('the rules of a webhook', () => {
  it('say in words why a webhook cannot be saved', () => {
    const ok = { code: 'tickets', name: 'Tickets', url: 'https://hooks.corp.example/in', secret: 's', previous: '', types: ['ci.created' as const] };
    expect(webhookProblem(ok)).toBeNull();
    expect(webhookProblem({ ...ok, code: 'Bad code' })).toContain('code');
    expect(webhookProblem({ ...ok, url: 'http://hooks.corp.example/in' })).toContain('https://');
    expect(webhookProblem({ ...ok, url: 'https://user@hooks.corp.example/in' })).toContain('https://');
    expect(webhookProblem({ ...ok, secret: '../etc' })).toContain('secret');
    expect(webhookProblem({ ...ok, types: [] })).toContain('type of event');
  });

  it('show the host only, and the state and the errors in words', () => {
    expect(hostOf('https://hooks.corp.example:8443/in/t0k3n?key=1')).toBe('hooks.corp.example:8443');
    // An address that does not parse is never shown whole: it may hold a token.
    expect(hostOf('not a url /t0k3n')).toBe('(invalid address)');
    expect(webhookState({ enabled: false, disabled_reason: 'gone', failing_since: null })).toContain('no longer wants calls');
    expect(webhookState({ enabled: false, disabled_reason: 'failing', failing_since: 'x' })).toContain('3 days');
    expect(webhookState({ enabled: true, disabled_reason: null, failing_since: 'x' })).toBe('On, failing');
    expect(errorLabel('secret_missing')).toContain('secret');
    expect(errorLabel(null)).toBe('');
  });
});

describe('the page Webhooks', () => {
  it('lists the webhooks with their host, events and state, never the path of the address', async () => {
    const { el } = await render();
    expect(el.querySelector('h1')?.textContent).toContain('Webhooks');
    const table = el.querySelector('#webhooks')!.textContent!;
    expect(table).toContain('Ticket tool');
    expect(table).toContain('hooks.corp.example');
    expect(table).not.toContain('t0k3n');
    expect(table).toContain('Item created, Item changed · Alpha Retail');
    expect(table).toContain('On');
    expect(el.querySelector('#webhooks-off')).toBeNull();
  });

  it('says when the deployer has allowed no host', async () => {
    const fake = new FakeNotify();
    fake.list = { on: false, items: [] };
    const { el } = await render(fake);
    expect(el.querySelector('#webhooks-off')?.textContent).toContain('Webhooks are off');
    expect(el.querySelector('#webhooks-none')?.textContent).toContain('No webhook is set up.');
  });

  it('adds a webhook with its event types and organization, and checks the address first', async () => {
    const fake = new FakeNotify();
    const { el, fixture } = await render(fake);
    await openForms(el, fixture);
    type(el, '#ha-code', 'alerts');
    type(el, '#ha-name', 'Alerts');
    type(el, '#ha-url', 'http://alerts.corp.example/in');
    type(el, '#ha-secret', 'alerts-secret');
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(el.querySelector('[role=alert]')?.textContent).toContain('https://');
    expect(fake.added).toEqual([]);
    type(el, '#ha-url', 'https://alerts.corp.example/in');
    el.querySelector<HTMLInputElement>('#ha-type-note\\.added')!.click();
    el.querySelector<HTMLInputElement>('#ha-type-ci\\.deleted')!.click();
    const org = el.querySelector<HTMLSelectElement>('#ha-org')!;
    org.value = 'org-a';
    org.dispatchEvent(new Event('change'));
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(fake.added).toEqual([
      {
        code: 'alerts',
        name: 'Alerts',
        url: 'https://alerts.corp.example/in',
        secret_name: 'alerts-secret',
        previous_secret_name: null,
        trigger: { event_types: ['ci.created', 'ci.updated', 'note.added'], organization_id: 'org-a' },
      },
    ]);
    expect(el.querySelector('[role=status]')?.textContent).toContain('Alerts is added.');
  });

  it('shows the message of the server when it refuses the address', async () => {
    const fake = new FakeNotify();
    fake.failAdd = new ApiError(422, 'the host evil.example is not allowed (CAIRN_WEBHOOK_ALLOWED_HOSTS)');
    const { el, fixture } = await render(fake);
    await openForms(el, fixture);
    type(el, '#ha-code', 'evil');
    type(el, '#ha-name', 'Evil');
    type(el, '#ha-url', 'https://evil.example/in');
    type(el, '#ha-secret', 's');
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(el.querySelector('[role=alert]')?.textContent).toContain('not allowed');
  });

  it('changes a webhook and its trigger, and turns it off', async () => {
    const fake = new FakeNotify();
    const { el, fixture } = await render(fake);
    el.querySelector<HTMLButtonElement>('#change-tickets')!.click();
    await settled(fixture);
    const dialog = el.querySelector('dialog')!;
    expect(dialog.querySelector<HTMLInputElement>('#hc-url')!.value).toBe('https://hooks.corp.example/in/t0k3n');
    dialog.querySelector<HTMLInputElement>('#hc-enabled')!.click();
    dialog.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(fake.changed).toEqual([
      [
        'tickets',
        {
          name: 'Ticket tool',
          url: 'https://hooks.corp.example/in/t0k3n',
          secret_name: 'tickets-secret',
          previous_secret_name: null,
          enabled: false,
          row_version: 2,
        },
      ],
    ]);
    expect(fake.triggersChanged).toEqual([['tickets', { event_types: ['ci.created', 'ci.updated'], organization_id: 'org-a', row_version: 1 }]]);
  });

  it('shows the deliveries, sends a test and queues a failed delivery again', async () => {
    const fake = new FakeNotify();
    const { el, fixture } = await render(fake);
    el.querySelector<HTMLButtonElement>('#deliveries-tickets')!.click();
    await settled(fixture);
    expect(fake.asked).toEqual([{ limit: 50 }]);
    const table = el.querySelector('#deliveries')!.textContent!;
    expect(table).toContain('Failed');
    expect(table).toContain('HTTP 500: The receiver answered with an error');
    expect(table).toContain('2 events · Alpha Retail');
    el.querySelector<HTMLButtonElement>('#retry-7')!.click();
    await settled(fixture);
    expect(fake.retried).toEqual([['tickets', 7]]);
    expect(el.querySelector('#retry-6')).toBeNull();
    el.querySelector<HTMLButtonElement>('#test-tickets')!.click();
    await settled(fixture);
    expect(fake.tested).toEqual(['tickets']);
    expect(el.querySelector('[role=status]')?.textContent).toContain('A test call to Ticket tool is queued.');
  });

  it('is a lazy page of the Administration area, for administrators', () => {
    const route = routes.find((r) => r.path === 'webhooks');
    expect(route?.loadComponent).toBeDefined();
    expect(route?.component).toBeUndefined();
    expect(route?.title).toBe('Webhooks · Cairn');
    expect(AREA_ITEMS.find((i) => i.route === 'webhooks')).toMatchObject({ label: 'Webhooks', group: 'System', profiles: ['administrator'] });
    expect(NAV_ITEMS.find((i) => i.route === 'webhooks')).toMatchObject({ label: 'Webhooks', group: 'Administration', profiles: ['administrator'] });
  });
});
