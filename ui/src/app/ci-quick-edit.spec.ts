import { Component, viewChild } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { CiSources, Contact, FieldSources } from './api';
import { ApiError } from './api.service';
import { CiDetail } from './ci-detail';
import { isRole, lifecycleChoices, quickLabel } from './ci-quick-edit';
import { ReconApi } from './recon-api';
import { Rights } from './rights';
import { FakeApi, ci, providers, settled } from './testing';
import { OpenForm } from './ui/open-form';
import { fedBySources } from './value-origin';

// Quick edit, closed forms and "Where does this value come from" on the item page (UX plan step U12).

function contact(id: string, role: string, name: string): Contact {
  return {
    id,
    ci_id: '1',
    role,
    role_label: quickLabel(role as 'owner'),
    party: { id: `p-${id}`, kind: 'person', name, active: true },
    row_version: 1,
    created_at: '2026-12-01T10:00:00Z',
    updated_at: '2026-12-01T10:00:00Z',
  };
}

function field(name: string, kinds: ('manual' | 'push')[]): FieldSources {
  return {
    field: name,
    label: name,
    value: 4,
    claimed: kinds.length > 0,
    winner: null,
    differs: false,
    set_by_hand: kinds.includes('manual') ? { actor: 'olga', at: null, wins: true } : null,
    claims: kinds.map((kind) => ({ source: kind, source_label: kind, kind, value: 4, wins: kind === 'manual', run_id: null, observed_at: null, actor: null, why: null, hidden: false })),
  } as FieldSources;
}

class Api extends FakeApi {
  people = [{ id: 'pat', kind: 'person', name: 'Pat Sample', note: 'IT' }];
  classLifecycleTransitions(): Promise<{ defined_on: string; transitions: { from: string; to: string }[] }> {
    return Promise.resolve({ defined_on: 'ci', transitions: [{ from: 'active', to: 'retired' }] });
  }
}

class FakeRecon {
  panel: CiSources = { ci_id: '1', name: 'srv-a', may_unlock: true, fields: [field('attr:cpu_count', ['manual', 'push']), field('attr:ram_gb', ['manual'])], records: [] };
  ciSources(): Promise<CiSources> {
    return Promise.resolve(this.panel);
  }
}

async function open(api: FakeApi, extra: unknown[] = []) {
  localStorage.clear();
  TestBed.configureTestingModule({ providers: [...providers(api), { provide: ReconApi, useValue: new FakeRecon() }, ...extra] });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl('/cis/1', CiDetail);
  await settled(harness.fixture);
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

function set(el: HTMLElement, selector: string, value: string, event = 'change'): void {
  const control = el.querySelector(selector) as HTMLInputElement | HTMLSelectElement;
  control.value = value;
  control.dispatchEvent(new Event(event));
}

function submit(el: HTMLElement): void {
  el.querySelector('#quick-edit')?.dispatchEvent(new Event('submit', { cancelable: true }));
}

describe('quick edit helpers', () => {
  it('name the fields and tell the roles apart', () => {
    expect(quickLabel('support_team')).toBe('Support team');
    expect(isRole('owner')).toBe(true);
    expect(isRole('lifecycle')).toBe(false);
  });

  it('offer the lifecycle states the rules allow, and the state of the item', () => {
    const states = ['planned', 'active', 'retired'].map((code) => ({ code, label: code, is_operational: true }));
    expect(lifecycleChoices(states, 'active', new Set(['retired'])).map((s) => s.code)).toEqual(['active', 'retired']);
    expect(lifecycleChoices(states, 'active', null).length).toBe(3);
  });

  it('say which fields a source feeds: a field only ever set by hand has no source to show', () => {
    const fields = fedBySources({ fields: [field('attr:cpu_count', ['manual', 'push']), field('attr:ram_gb', ['manual']), field('name', [])] });
    expect([...fields]).toEqual(['attr:cpu_count']);
  });
});

describe('quick edit on the item page', () => {
  it('shows the owner and the support team in the key facts, each field with a button to change it', async () => {
    const api = new Api();
    api.ciContacts = [contact('k1', 'owner', 'Marie Laurent')];
    const { el } = await open(api);
    expect(el.querySelector('#fact-owner')?.textContent).toContain('Marie Laurent');
    expect(el.querySelector('#fact-support_team')?.textContent).toContain('Not set');
    const labels = ['owner', 'support_team', 'criticality', 'lifecycle'].map((f) => el.querySelector(`#quick-${f}`)?.getAttribute('aria-label'));
    expect(labels).toEqual(['Change the owner', 'Change the support team', 'Change the criticality', 'Change the lifecycle']);
    // A pencil button: the text of the fact stays the value.
    expect(el.querySelector('#fact-criticality')?.textContent?.trim()).toBe('Not set');
  });

  it('changes the criticality with the reason in a side panel, then shows the page again', async () => {
    const api = new Api();
    const { harness, el } = await open(api);
    (el.querySelector('#quick-criticality') as HTMLButtonElement).click();
    await settled(harness.fixture);
    const drawer = el.querySelector('dialog.c-drawer') as HTMLElement;
    expect(drawer.querySelector('h2')?.textContent).toContain('Change the criticality');
    set(el, '#q-criticality', 'high');
    set(el, '#q-reason', 'new SLA', 'input');
    submit(el);
    await settled(harness.fixture);
    expect(api.writes[0]).toEqual(['updateCi', '1', { criticality: 'high', row_version: 1 }, expect.objectContaining({ reason: 'new SLA' })]);
    expect(el.querySelector('dialog.c-drawer')).toBeNull();
  });

  it('offers only the lifecycle states the rules allow', async () => {
    const api = new Api();
    const { harness, el } = await open(api);
    (el.querySelector('#quick-lifecycle') as HTMLButtonElement).click();
    await settled(harness.fixture);
    const options = Array.from((el.querySelector('#q-lifecycle') as HTMLSelectElement).options).map((o) => o.value);
    expect(options).toEqual(['active']);
  });

  it('puts a new owner in the place of the old one, with the same reason', async () => {
    const api = new Api();
    api.ciContacts = [contact('k1', 'owner', 'Marie Laurent'), contact('k2', 'support_team', 'App Ops')];
    const { harness, el } = await open(api);
    (el.querySelector('#quick-owner') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(el.querySelector('#quick-now')?.textContent).toContain('Marie Laurent');
    submit(el);
    await settled(harness.fixture);
    expect(el.querySelector('#quick-error')?.textContent).toContain('Choose a person or a team first.');
    // The picker of the panel is the one of the contacts: choose a person found by name.
    const picker = el.querySelector('dialog.c-drawer app-contact-picker') as HTMLElement;
    expect(picker.querySelector('legend')?.textContent).toContain('New owner');
    set(el, '#q-reason', 'Marie left', 'input');
    const component = harness.fixture.debugElement.query((d) => d.name === 'app-ci-quick-edit').componentInstance as { party: { set(v: string): void } };
    component.party.set('pat');
    submit(el);
    await settled(harness.fixture);
    expect(api.writes).toEqual([
      ['addContact', '1', 'pat', 'owner', expect.objectContaining({ reason: 'Marie left' })],
      ['removeContact', '1', 'k1', expect.objectContaining({ reason: 'Marie left' })],
    ]);
    expect(el.querySelector('dialog.c-drawer')).toBeNull();
  });

  it('shows the message of the server when it refuses the change, and keeps the panel open', async () => {
    const api = new Api();
    api.writeError = new ApiError(403, 'your roles do not allow changing this item');
    const { harness, el } = await open(api);
    (el.querySelector('#quick-criticality') as HTMLButtonElement).click();
    await settled(harness.fixture);
    set(el, '#q-criticality', 'low');
    submit(el);
    await settled(harness.fixture);
    expect(el.querySelector('#quick-error')?.textContent).toContain('The criticality could not be saved: your roles do not allow changing this item.');
    expect(el.querySelector('dialog.c-drawer')).not.toBeNull();
  });

  it('opens the quick edit of the owner from the pill "No owner"', async () => {
    const api = new Api();
    const { harness, el } = await open(api);
    const pill = el.querySelector('#pill-owner') as HTMLElement;
    expect(pill.tagName).toBe('BUTTON');
    pill.click();
    await settled(harness.fixture);
    expect(el.querySelector('dialog.c-drawer h2')?.textContent).toContain('Change the owner');
  });

  it('has no quick edit for a person who may not change the item', async () => {
    const api = new Api();
    const reader = { provide: Rights, useValue: { can: () => false, canWriteOrg: () => false, isAdmin: () => false } };
    const { el } = await open(api, [reader]);
    expect(el.querySelector('#fact-owner')).not.toBeNull();
    expect(el.querySelector('[id^=quick-]')).toBeNull();
    expect(el.querySelector('#pill-owner')?.tagName).toBe('A');
  });
});

describe('closed forms and value origins on the item page', () => {
  it('draws no form until asked: each "Add" is a button', async () => {
    const api = new Api();
    api.rules = [{ rel_type: 'runs_on', direction: 'outgoing', label: 'runs on', other_class: 'server', other_class_label: 'Server', max_targets: null }];
    const { el } = await open(api);
    expect(el.querySelector('#contact-add-open')?.textContent).toContain('Add a contact');
    expect(el.querySelector('app-ci-contacts form')).toBeNull();
    const { el: all } = await reopen(api, '/cis/1?tab=relations');
    expect(all.querySelector('#rel-add-open')?.textContent).toContain('Add a relationship');
    expect(all.querySelector('app-rel-add form')).toBeNull();
  });

  it('shows "Where does this value come from" only on the fields a source feeds', async () => {
    const api = new Api();
    api.ci = ci('1', 'srv-a', 'server', { cpu_count: 4, ram_gb: 8 });
    const { el } = await open(api);
    expect(el.querySelector('#origin-cpu_count')).not.toBeNull();
    expect(el.querySelector('#origin-ram_gb')).toBeNull();
  });
});

async function reopen(api: FakeApi, url: string) {
  TestBed.resetTestingModule();
  TestBed.configureTestingModule({ providers: [...providers(api), { provide: ReconApi, useValue: new FakeRecon() }] });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl(url, CiDetail);
  await settled(harness.fixture);
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

@Component({
  imports: [OpenForm],
  template: `
    <app-open-form label="Add a thing" buttonId="thing-open">
      <ng-template><form><input id="thing-name" /><button type="button" id="thing-cancel" (click)="form()?.close()">Cancel</button></form></ng-template>
    </app-open-form>
  `,
})
class Host {
  readonly form = viewChild(OpenForm);
}

describe('OpenForm', () => {
  it('opens on its button with the focus on the first field, and gives the focus back on close', async () => {
    const fixture = TestBed.createComponent(Host);
    document.body.appendChild(fixture.nativeElement);
    await settled(fixture);
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('form')).toBeNull();
    (el.querySelector('#thing-open') as HTMLButtonElement).click();
    await settled(fixture);
    await drawn();
    expect(document.activeElement?.id).toBe('thing-name');
    (el.querySelector('#thing-cancel') as HTMLButtonElement).click();
    await settled(fixture);
    await drawn();
    expect(el.querySelector('form')).toBeNull();
    expect(document.activeElement?.id).toBe('thing-open');
    fixture.nativeElement.remove();
  });
});

/** Waits for the next turn, after `whenDrawn` of ui/later.ts has run. */
function drawn(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve));
}
