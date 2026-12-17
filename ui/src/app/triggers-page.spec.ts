import { TestBed } from '@angular/core/testing';
import { FilterField, Metamodel, NotifyTrigger, NotifyTriggerList, OrganizationNode, QueryCheck, SearchQuery, TriggerIn, TriggerPatch, Webhook, WebhookList } from './api';
import { AREA_ITEMS } from './admin-items';
import { routes } from './app.routes';
import { NAV_ITEMS } from './nav-items';
import { NotifyApi } from './notify-api';
import { SearchApi } from './search-api';
import { FakeApi, openForms, providers, settled } from './testing';
import { TriggersPage, originsText, sameJson, triggerProblem, triggerState } from './triggers-page';

function trigger(extra: Partial<NotifyTrigger> = {}): NotifyTrigger {
  return {
    code: 'critical-apps',
    name: 'Critical applications',
    description: null,
    event_types: ['ci.created', 'ci.updated'],
    origins: ['api', 'csv', 'job', 'ui'],
    organization: { id: 'org-a', name: 'Alpha Retail' },
    class_code: 'application',
    class_label: 'Application',
    condition: { field: 'name', op: 'eq', value: 'billing' },
    state: 'ok',
    problem: null,
    action: 'webhook',
    webhook: 'tickets',
    enabled: true,
    created_by: 'ada',
    created_at: '2026-12-17T10:00:00Z',
    updated_by: 'ada',
    updated_at: '2026-12-17T10:00:00Z',
    row_version: 3,
    ...extra,
  };
}

function hook(): Webhook {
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
    row_version: 1,
    triggers: [],
    deliveries: { queued: 0, sent: 0, failed: 0, last_sent_at: null },
  };
}

class FakeNotify {
  items: NotifyTrigger[] = [trigger(), trigger({ code: 'broken', name: 'Broken one', state: 'needs_fix', problem: 'the condition: where.field: there is no field attr:gone' })];
  hooks: WebhookList = { on: true, items: [hook()] };
  added: TriggerIn[] = [];
  changed: [string, TriggerPatch][] = [];
  removed: string[] = [];

  triggers(): Promise<NotifyTriggerList> {
    return Promise.resolve({ items: this.items });
  }
  webhooks(): Promise<WebhookList> {
    return Promise.resolve(this.hooks);
  }
  addTrigger(body: TriggerIn): Promise<NotifyTrigger> {
    this.added.push(body);
    return Promise.resolve(trigger({ code: body.code }));
  }
  updateTrigger(code: string, body: TriggerPatch): Promise<NotifyTrigger> {
    this.changed.push([code, body]);
    return Promise.resolve(trigger());
  }
  removeTrigger(code: string): Promise<void> {
    this.removed.push(code);
    return Promise.resolve();
  }
}

const FIELDS: FilterField[] = [
  { field: 'name', label: 'Name', kind: 'text', data_type: null, operators: ['eq', 'contains', 'is_set'], values: null, sortable: true },
];

class FakeSearch implements Partial<SearchApi> {
  checks: SearchQuery[] = [];
  result: QueryCheck = { valid: true, errors: [] };

  check(query: SearchQuery): Promise<QueryCheck> {
    this.checks.push(query);
    return Promise.resolve(this.result);
  }
  fields(): Promise<FilterField[]> {
    return Promise.resolve(FIELDS);
  }
  metamodel(): Promise<Metamodel> {
    return Promise.resolve({ version: 1, classes: [], rel_types: [], rel_rules: [] });
  }
}

class FakeParties extends FakeApi {
  organizationTree(): Promise<OrganizationNode[]> {
    const node = (id: string, name: string, depth: number) => ({ id, name, depth, active: true }) as OrganizationNode;
    return Promise.resolve([node('org-g', 'Omega Group', 0), node('org-a', 'Alpha Retail', 1)]);
  }
}

async function render(fake = new FakeNotify(), search = new FakeSearch()) {
  TestBed.configureTestingModule({
    providers: [...providers(new FakeParties()), { provide: NotifyApi, useValue: fake }, { provide: SearchApi, useValue: search }],
  });
  const fixture = TestBed.createComponent(TriggersPage);
  await settled(fixture);
  return { fixture, fake, search, el: fixture.nativeElement as HTMLElement };
}

function type(el: Element, selector: string, value: string): void {
  const input = el.querySelector<HTMLInputElement>(selector)!;
  input.value = value;
  input.dispatchEvent(new Event('input'));
}

function choose(el: Element, selector: string, value: string): void {
  const select = el.querySelector<HTMLSelectElement>(selector)!;
  select.value = value;
  select.dispatchEvent(new Event('change'));
}

describe('the rules of a trigger', () => {
  it('say in words why a trigger cannot be saved, and its state', () => {
    const ok = { code: 'apps', name: 'Apps', types: ['ci.created'], origins: ['ui'], webhook: 'tickets' };
    expect(triggerProblem(ok)).toBeNull();
    expect(triggerProblem({ ...ok, code: 'Bad code' })).toContain('code');
    expect(triggerProblem({ ...ok, types: [] })).toContain('type of event');
    expect(triggerProblem({ ...ok, origins: [] })).toContain('origin');
    expect(triggerProblem({ ...ok, webhook: '' })).toContain('webhook');
    expect(triggerState({ enabled: true, state: 'ok', problem: null })).toBe('On');
    expect(triggerState({ enabled: false, state: 'ok', problem: null })).toBe('Off');
    expect(triggerState({ enabled: true, state: 'needs_fix', problem: 'the class no longer exists' })).toBe('Needs a fix: The class no longer exists');
    expect(originsText(['sync', 'ui'])).toBe('Web UI, Sync (connector runs)');
  });
});

describe('the page Triggers', () => {
  it('lists the triggers with their events, origins, items, webhook and state', async () => {
    const { el } = await render();
    expect(el.querySelector('h1')?.textContent).toContain('Triggers');
    const rows = [...el.querySelectorAll('#triggers tbody tr')].map((r) => r.textContent!.replace(/\s+/g, ' '));
    expect(rows[0]).toContain('Item created, Item changed');
    expect(rows[0]).toContain('From: Web UI, API, CSV import, Job');
    expect(rows[0]).toContain('Alpha Retail · Application');
    expect(rows[0]).toContain('Only the items that fit its conditions');
    expect(rows[0]).toContain('tickets');
    expect(rows[1]).toContain('Needs a fix: The condition: where.field: there is no field attr:gone');
  });

  it('adds a trigger with sync, a class and a condition built with the condition builder', async () => {
    const { el, fixture, fake, search } = await render();
    await openForms(el, fixture);
    type(el, '#ta-code', 'synced-apps');
    type(el, '#ta-name', 'Synced applications');
    el.querySelector<HTMLInputElement>('#ta-origin-sync')!.click();
    choose(el, '#ta-org', 'org-a');
    choose(el, '#ta-class', 'application');
    await settled(fixture);
    [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Add a condition')!.click();
    await settled(fixture);
    choose(el, 'select[id^="taq-"][id$="-first"]', 'name');
    await settled(fixture);
    choose(el, 'select[id^="taq-"][id$="-op"]', 'is_set');
    await settled(fixture);
    expect(el.querySelector('#ta-words')?.textContent).toContain('Only the items that match');
    search.result = { valid: false, errors: ['where.op: this test does not fit'] };
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(fake.added).toEqual([]);
    expect(el.querySelector('.field-error[id^="taq-"]')?.textContent).toContain('This test does not fit.');
    search.result = { valid: true, errors: [] };
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(search.checks.at(-1)).toEqual({ v: 1, class: 'application', include_obsolete: true, where: { field: 'name', op: 'is_set' } });
    expect(fake.added).toEqual([
      {
        code: 'synced-apps',
        name: 'Synced applications',
        description: null,
        event_types: ['ci.created', 'ci.updated', 'ci.deleted'],
        origins: ['ui', 'api', 'csv', 'job', 'sync'],
        organization_id: 'org-a',
        class_code: 'application',
        condition: { field: 'name', op: 'is_set' },
        webhook: 'tickets',
      },
    ]);
    expect(el.querySelector('[role=status]')?.textContent).toContain('Synced applications is added.');
  });

  it('changes a trigger and sends its condition only when it changed', async () => {
    const { el, fixture, fake } = await render();
    el.querySelector<HTMLButtonElement>('#change-critical-apps')!.click();
    await settled(fixture);
    const dialog = el.querySelector('dialog')!;
    expect(dialog.querySelector<HTMLInputElement>('#tc-name')!.value).toBe('Critical applications');
    expect(dialog.querySelector<HTMLInputElement>('#tc-origin-sync')!.checked).toBe(false);
    dialog.querySelector<HTMLInputElement>('#tc-enabled')!.click();
    dialog.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(fake.changed).toEqual([
      [
        'critical-apps',
        {
          name: 'Critical applications',
          description: null,
          event_types: ['ci.created', 'ci.updated'],
          origins: ['api', 'csv', 'job', 'ui'],
          organization_id: 'org-a',
          webhook: 'tickets',
          enabled: false,
          row_version: 3,
        },
      ],
    ]);
  });

  it('renames a trigger that needs a fix without checking its condition again, and checks a changed one', async () => {
    const { el, fixture, fake, search } = await render();
    el.querySelector<HTMLButtonElement>('#change-broken')!.click();
    await settled(fixture);
    const dialog = el.querySelector('dialog')!;
    search.result = { valid: false, errors: ['where.field: there is no field attr:gone'] };
    type(dialog, '#tc-name', 'Broken, renamed');
    dialog.querySelector<HTMLInputElement>('#tc-enabled')!.click();
    dialog.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(search.checks).toEqual([]);
    expect(fake.changed.length).toBe(1);
    const [code, body] = fake.changed[0];
    expect(code).toBe('broken');
    expect(body.name).toBe('Broken, renamed');
    expect(body.enabled).toBe(false);
    expect('condition' in body).toBe(false);
    expect('class_code' in body).toBe(false);
    // A new class: the condition is checked again, and a condition that does not fit stops the save.
    el.querySelector<HTMLButtonElement>('#change-broken')!.click();
    await settled(fixture);
    choose(el.querySelector('dialog')!, '#tc-class', '');
    await settled(fixture);
    el.querySelector<HTMLFormElement>('dialog form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(search.checks.length).toBe(1);
    expect(fake.changed.length).toBe(1);
  });

  it('compares two conditions whatever the order of their keys', () => {
    expect(sameJson({ op: 'eq', field: 'name', value: 'a' }, { field: 'name', op: 'eq', value: 'a' })).toBe(true);
    expect(sameJson({ and: [{ field: 'name', op: 'is_set' }] }, { and: [{ op: 'is_set', field: 'name' }] })).toBe(true);
    expect(sameJson({ field: 'name', op: 'eq', value: 'a' }, { field: 'name', op: 'eq', value: 'b' })).toBe(false);
    expect(sameJson(null, null)).toBe(true);
    expect(sameJson(null, { field: 'name', op: 'is_set' })).toBe(false);
  });

  it('removes a trigger', async () => {
    const { el, fixture, fake } = await render();
    el.querySelector<HTMLButtonElement>('#remove-broken')!.click();
    await settled(fixture);
    el.querySelector<HTMLFormElement>('dialog form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(fake.removed).toEqual(['broken']);
  });

  it('asks for a webhook first when there is none', async () => {
    const fake = new FakeNotify();
    fake.items = [];
    fake.hooks = { on: true, items: [] };
    const { el } = await render(fake);
    expect(el.querySelector('#triggers-none')?.textContent).toContain('No trigger is set up.');
    expect(el.querySelector('#triggers-no-webhook a')?.getAttribute('href')).toBe('/webhooks');
  });

  it('is a lazy page of the Administration area, for administrators', () => {
    const route = routes.find((r) => r.path === 'triggers');
    expect(route?.loadComponent).toBeDefined();
    expect(route?.component).toBeUndefined();
    expect(route?.title).toBe('Triggers · Cairn');
    expect(AREA_ITEMS.find((i) => i.route === 'triggers')).toMatchObject({ label: 'Triggers', group: 'System', profiles: ['administrator'] });
    expect(NAV_ITEMS.find((i) => i.route === 'triggers')).toMatchObject({ label: 'Triggers', group: 'Administration', profiles: ['administrator'] });
  });
});
