import { TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { NotifyTrigger, NotifyTriggerList, OrganizationNode, TriggerIn, TriggerPatch, WebhookList } from './api';
import { ContactPicker } from './contact-picker';
import { NotifyApi } from './notify-api';
import { FakeApi, openForms, providers, settled } from './testing';
import { TriggersPage, actionText, triggerProblem } from './triggers-page';

// Phase 7 step 7 (ADR 0073): the action "Notify people in Cairn" of the page Triggers, with its recipients (the
// contact roles of the item, and people and teams picked with the contact picker) and the lifecycle states.

function notifying(extra: Partial<NotifyTrigger> = {}): NotifyTrigger {
  return {
    code: 'my-items',
    name: 'Tell the contacts of an item when it is retired, deleted or moved',
    description: null,
    event_types: ['ci.deleted', 'ci.lifecycle_changed', 'ci.moved', 'ci.moved_out'],
    origins: ['api', 'csv', 'job', 'ui'],
    organization: null,
    class_code: null,
    class_label: null,
    condition: null,
    lifecycle_to: ['retired'],
    state: 'ok',
    problem: null,
    action: 'notify',
    webhook: null,
    recipients: { people: [{ id: 'p-1', name: 'Ana Example' }], teams: [], contact_roles: [{ code: 'owner', label: 'Owner' }] },
    enabled: false,
    created_by: 'migration 0085',
    created_at: '2026-12-17T10:00:00Z',
    updated_by: 'migration 0085',
    updated_at: '2026-12-17T10:00:00Z',
    row_version: 1,
    ...extra,
  };
}

class FakeNotify {
  items: NotifyTrigger[] = [notifying()];
  hooks: WebhookList = { on: true, items: [] };
  added: TriggerIn[] = [];
  changed: [string, TriggerPatch][] = [];

  triggers(): Promise<NotifyTriggerList> {
    return Promise.resolve({ items: this.items });
  }
  webhooks(): Promise<WebhookList> {
    return Promise.resolve(this.hooks);
  }
  addTrigger(body: TriggerIn): Promise<NotifyTrigger> {
    this.added.push(body);
    return Promise.resolve(notifying({ code: body.code }));
  }
  updateTrigger(code: string, body: TriggerPatch): Promise<NotifyTrigger> {
    this.changed.push([code, body]);
    return Promise.resolve(notifying());
  }
}

class FakeParties extends FakeApi {
  override roleList = [
    { code: 'owner', label: 'Owner', sort_order: 10, active: true },
    { code: 'support_team', label: 'Support team', sort_order: 40, active: true },
  ];
  organizationTree(): Promise<OrganizationNode[]> {
    return Promise.resolve([{ id: 'org-a', name: 'Alpha Retail', depth: 0, active: true } as OrganizationNode]);
  }
}

async function render(fake = new FakeNotify()) {
  const api = new FakeParties();
  api.states = [...api.states, { code: 'retired', label: 'Retired', is_operational: false }];
  TestBed.configureTestingModule({ providers: [...providers(api), { provide: NotifyApi, useValue: fake }] });
  const fixture = TestBed.createComponent(TriggersPage);
  await settled(fixture);
  return { fixture, fake, el: fixture.nativeElement as HTMLElement };
}

function type(el: Element, selector: string, value: string): void {
  const input = el.querySelector<HTMLInputElement>(selector)!;
  input.value = value;
  input.dispatchEvent(new Event('input'));
}

describe('the action notify of a trigger', () => {
  it('says who is told, and needs someone', () => {
    expect(actionText(notifying())).toBe('Notifies the owner, Ana Example');
    expect(actionText({ action: 'notify', webhook: null, recipients: { people: [], teams: [{ id: 't', name: 'Ops' }], contact_roles: [] } })).toBe('Notifies the team Ops');
    expect(actionText({ action: 'webhook', webhook: 'tickets', recipients: null })).toBe('tickets');
    const base = { code: 'x', name: 'X', types: ['ci.deleted'], origins: ['ui'], webhook: '' };
    expect(triggerProblem({ ...base, action: 'notify', recipients: 0 })).toContain('who is told');
    expect(triggerProblem({ ...base, action: 'notify', recipients: 1 })).toBeNull();
    expect(triggerProblem({ ...base })).toContain('webhook');
  });

  it('lists the seeded trigger with its lifecycle states and who it tells', async () => {
    const { el } = await render();
    const row = el.querySelector('#triggers tbody tr')!.textContent!.replace(/\s+/g, ' ');
    expect(row).toContain('Lifecycle changes to: Retired');
    expect(row).toContain('Notifies the owner, Ana Example');
    expect(row).toContain('Off');
    // No webhook: the page says how to add one, and still offers the form.
    expect(el.querySelector('#triggers-no-webhook a')?.getAttribute('href')).toBe('/webhooks');
    expect(el.querySelector('#trigger-add-open')).not.toBeNull();
  });

  it('adds a trigger that tells the owners and a team of retired items', async () => {
    const { el, fixture, fake } = await render();
    await openForms(el, fixture);
    type(el, '#ta-code', 'retired-apps');
    type(el, '#ta-name', 'Retired applications');
    expect(el.querySelector<HTMLInputElement>('#ta-action-notify')!.checked).toBe(true); // no webhook: notify
    el.querySelector<HTMLInputElement>('#ta-type-ci\\.lifecycle_changed')!.click();
    await settled(fixture);
    el.querySelector<HTMLInputElement>('#ta-to-retired')!.click();
    el.querySelector<HTMLInputElement>('#ta-role-owner')!.click();
    const picker = fixture.debugElement.query(By.directive(ContactPicker)).componentInstance as ContactPicker;
    picker.chosen.emit({ id: 't-1', name: 'Ops', kind: 'team' });
    picker.chosen.emit({ id: 't-1', name: 'Ops', kind: 'team' });
    await settled(fixture);
    expect(el.querySelector('.c-triggers__who')?.textContent).toContain('Ops');
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(fake.added).toEqual([
      {
        code: 'retired-apps',
        name: 'Retired applications',
        description: null,
        event_types: ['ci.created', 'ci.updated', 'ci.lifecycle_changed', 'ci.deleted'],
        origins: ['ui', 'api', 'csv', 'job'],
        organization_id: null,
        class_code: null,
        condition: null,
        action: 'notify',
        recipients: { people: [], teams: ['t-1'], contact_roles: ['owner'] },
        lifecycle_to: ['retired'],
      },
    ]);
  });

  it('turns the seeded trigger on and keeps its recipients and states', async () => {
    const { el, fixture, fake } = await render();
    el.querySelector<HTMLButtonElement>('#change-my-items')!.click();
    await settled(fixture);
    const dialog = el.querySelector('dialog')!;
    expect(dialog.querySelector<HTMLInputElement>('#tc-role-owner')!.checked).toBe(true);
    expect(dialog.querySelector<HTMLInputElement>('#tc-to-retired')!.checked).toBe(true);
    dialog.querySelector<HTMLInputElement>('#tc-enabled')!.click();
    dialog.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(fake.changed).toEqual([
      [
        'my-items',
        {
          name: 'Tell the contacts of an item when it is retired, deleted or moved',
          description: null,
          event_types: ['ci.deleted', 'ci.lifecycle_changed', 'ci.moved', 'ci.moved_out'],
          origins: ['api', 'csv', 'job', 'ui'],
          organization_id: null,
          recipients: { people: ['p-1'], teams: [], contact_roles: ['owner'] },
          enabled: true,
          row_version: 1,
        },
      ],
    ]);
  });
});
