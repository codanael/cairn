import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { CiDetail } from './ci-detail';
import { CiForm } from './ci-form';
import { CiList } from './ci-list';
import { Contact, PersonPage, TeamPage } from './api';
import { ApiError, PartyQuery } from './api.service';
import { describeContactChange } from './format';
import { PartyContacts } from './party-contacts';
import { FakeApi, ci, openForms, providers, settled } from './testing';

/** Contacts with a role on an item, and business criticality (roadmap 2.3). */

const contact = (id: string, role: string, label: string, kind: 'person' | 'team', name: string): Contact => ({
  id,
  ci_id: '1',
  role,
  role_label: label,
  party: { id: `p-${id}`, kind, name, active: true },
  row_version: 1,
  created_at: '2026-12-01T10:00:00Z',
  updated_at: '2026-12-01T10:00:00Z',
});

class ContactApi extends FakeApi {
  peopleQueries: PartyQuery[] = [];
  listPeople(query: PartyQuery): Promise<PersonPage> {
    this.peopleQueries.push(query);
    return Promise.resolve({
      items: [{ id: 'pat', name: 'Pat Sample', email: null, active: true, organization: { id: 'o1', name: 'Retail', active: true } }],
      total: 1,
      limit: 10,
      offset: 0,
    });
  }
  listTeams(): Promise<TeamPage> {
    return Promise.resolve({
      items: [{ id: 'ops', name: 'Pat Ops', active: true, organization: { id: 'o2', name: 'IT', active: true }, members: 2 }],
      total: 1,
      limit: 10,
      offset: 0,
    });
  }
}

async function openDetail(api: FakeApi) {
  TestBed.configureTestingModule({ providers: providers(api) });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl('/cis/1', CiDetail);
  await settled(harness.fixture);
  return harness;
}

function section(el: HTMLElement): HTMLElement {
  return el.querySelector('app-ci-contacts') as HTMLElement;
}

describe('Contacts on the item page', () => {
  it('lists the people and teams with their role, linked to their page', async () => {
    const api = new ContactApi();
    api.ciContacts = [contact('k1', 'owner', 'Owner', 'person', 'Pat Sample'), contact('k2', 'support_team', 'Support team', 'team', 'App Ops')];
    const el = (await openDetail(api)).routeNativeElement as HTMLElement;
    const rows = Array.from(section(el).querySelectorAll('tbody tr'));
    expect(rows.map((r) => r.querySelector('td')?.textContent?.trim())).toEqual(['Owner', 'Support team']);
    expect(rows[0].querySelector('a')?.getAttribute('href')).toBe('/people/p-k1');
    expect(rows[1].querySelector('a')?.getAttribute('href')).toBe('/teams/p-k2');
    expect(rows[1].textContent).toContain('Team');
  });

  it('says when there are none, and offers only the active roles', async () => {
    const api = new ContactApi();
    const harness = await openDetail(api);
    const el = harness.routeNativeElement as HTMLElement;
    expect(section(el).textContent).toContain('No contacts are recorded.');
    // Changed for UX plan U12: the form stays closed until its button is clicked.
    await openForms(el, harness.fixture);
    const roles = Array.from((el.querySelector('#c-role') as HTMLSelectElement).options).map((o) => o.textContent?.trim());
    expect(roles).toEqual(['Choose a role', 'Owner', 'Support team']);
  });

  it('adds a person or a team found by name, with the reason', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const api = new ContactApi();
      const harness = await openDetail(api);
      const el = harness.routeNativeElement as HTMLElement;
      // Changed for UX plan U12: the form stays closed until its button is clicked.
      await openForms(el, harness.fixture);
      const form = section(el).querySelector('form') as HTMLFormElement;
      form.dispatchEvent(new Event('submit', { cancelable: true }));
      await settled(harness.fixture);
      expect(section(el).querySelector('[role=alert]')?.textContent).toContain('Choose a role first.');

      const role = el.querySelector('#c-role') as HTMLSelectElement;
      role.value = 'owner';
      role.dispatchEvent(new Event('change'));
      const search = el.querySelector('#c-party-search') as HTMLInputElement;
      search.value = 'pat';
      search.dispatchEvent(new Event('input'));
      await vi.advanceTimersByTimeAsync(300);
      await settled(harness.fixture);
      const choices = Array.from(section(el).querySelectorAll('input[name=c-party]'));
      expect(choices.length).toBe(2);
      expect(section(el).textContent).toContain('Team · IT');
      (choices[0] as HTMLInputElement).click();
      const reason = el.querySelector('#c-reason') as HTMLInputElement;
      reason.value = 'new owner';
      reason.dispatchEvent(new Event('input'));
      form.dispatchEvent(new Event('submit', { cancelable: true }));
      await settled(harness.fixture);
      expect(api.writes[0]).toEqual(['addContact', '1', 'pat', 'owner', expect.objectContaining({ reason: 'new owner' })]);
    } finally {
      vi.useRealTimers();
    }
  });

  it('removes a contact after a confirmation', async () => {
    const api = new ContactApi();
    api.ciContacts = [contact('k1', 'owner', 'Owner', 'person', 'Pat Sample')];
    const harness = await openDetail(api);
    const el = harness.routeNativeElement as HTMLElement;
    (section(el).querySelector('button[aria-label="Remove Owner Pat Sample"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(api.writes).toEqual([]);
    expect(section(el).textContent).toContain('Remove Pat Sample as owner?');
    section(el).querySelector('form.confirm')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(api.writes[0]).toEqual(['removeContact', '1', 'k1', expect.anything()]);
  });

  it('shows a refused change in words', async () => {
    const api = new ContactApi();
    api.ciContacts = [contact('k1', 'owner', 'Owner', 'person', 'Pat Sample')];
    api.writeError = new ApiError(403, 'you have no write access to the organization of this item');
    const harness = await openDetail(api);
    const el = harness.routeNativeElement as HTMLElement;
    (section(el).querySelector('button[aria-label="Remove Owner Pat Sample"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    section(el).querySelector('form.confirm')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(section(el).querySelector('[role=alert]')?.textContent).toContain('no write access');
  });

  it('has no add form or remove button without the right to change the item', async () => {
    const api = new ContactApi();
    api.ci = { ...ci('1', 'gone', 'application'), deleted_at: '2026-12-03T10:00:00Z' };
    api.ciContacts = [contact('k1', 'owner', 'Owner', 'person', 'Pat Sample')];
    const el = (await openDetail(api)).routeNativeElement as HTMLElement;
    expect(section(el).querySelector('form')).toBeNull();
    expect(section(el).querySelector('button')).toBeNull();
    expect(section(el).textContent).toContain('Pat Sample');
  });

  it('shows the contact changes in the history of the item', async () => {
    const api = new ContactApi();
    api.contactVersions = [
      {
        contact_id: 'k1',
        version: 1,
        op: 'I',
        at: '2026-12-05T10:00:00Z',
        diff: { party_id: [null, 'p1'], role: [null, 'owner'] },
        refs: { p1: 'Pat Sample' },
        change_set: { id: 3, actor: 'olga', reason: 'new owner', ticket_ref: null, request_id: null },
      },
    ];
    const el = (await openDetail(api)).routeNativeElement as HTMLElement;
    const history = Array.from(el.querySelectorAll('table')).at(-1) as HTMLTableElement;
    expect(history.textContent).toContain('Contact added');
    expect(history.textContent).toContain('person or team: Pat Sample');
    expect(history.textContent).toContain('new owner');
  });
});

describe('Business criticality', () => {
  it('shows the own criticality as plain text and where the effective one comes from', async () => {
    const api = new FakeApi();
    api.ci = { ...ci('1', 'srv-01', 'server'), criticality: null };
    api.effectiveCriticality = {
      ci_id: '1',
      criticality: null,
      effective_criticality: 'critical',
      source: { id: '9', name: 'svc-pay', class: 'business_service' },
      hidden_impacted: 0,
    };
    const el = (await openDetail(api)).routeNativeElement as HTMLElement;
    const facts = el.querySelector('dl.facts') as HTMLElement;
    const terms = Array.from(facts.querySelectorAll('dt')).map((t) => t.textContent?.trim());
    expect(terms).toEqual(expect.arrayContaining(['Criticality', 'Effective criticality']));
    expect(facts.textContent).toContain('Not set');
    expect(facts.textContent).toContain('Critical');
    expect(facts.querySelector('a[href="/cis/9"]')?.textContent).toBe('svc-pay');
    expect(el.querySelector('.badge, .pill')).toBeNull();
  });

  it('does not repeat the effective criticality when it is the item own', async () => {
    const api = new FakeApi();
    api.ci = { ...ci('1', 'svc', 'business_service'), criticality: 'high' };
    api.effectiveCriticality = { ci_id: '1', criticality: 'high', effective_criticality: 'high', source: null, hidden_impacted: 0 };
    const el = (await openDetail(api)).routeNativeElement as HTMLElement;
    expect(el.textContent).toContain('High');
    expect(el.textContent).not.toContain('Effective criticality');
    expect(el.textContent).not.toContain('Items of other organizations');
  });

  it('says how many impacted items of other organizations are not counted', async () => {
    const api = new FakeApi();
    api.ci = { ...ci('1', 'srv-01', 'server'), criticality: 'low' };
    api.effectiveCriticality = { ci_id: '1', criticality: 'low', effective_criticality: 'low', source: null, hidden_impacted: 3 };
    const el = (await openDetail(api)).routeNativeElement as HTMLElement;
    const facts = el.querySelector('dl.facts') as HTMLElement;
    const terms = Array.from(facts.querySelectorAll('dt')).map((t) => t.textContent?.trim());
    expect(terms).toContain('Effective criticality');
    expect(facts.textContent).toContain('Items of other organizations are not counted (3)');
    expect(facts.textContent).not.toContain('which its failure impacts');
  });

  it('is a field of the form: set on create, removed on edit', async () => {
    const api = new FakeApi();
    api.ci = { ...ci('5', 'svc', 'business_service'), criticality: 'high' };
    TestBed.configureTestingModule({ providers: providers(api) });
    const harness = await RouterTestingHarness.create();
    await harness.navigateByUrl('/cis/5/edit', CiForm);
    await settled(harness.fixture);
    const el = harness.routeNativeElement as HTMLElement;
    const select = el.querySelector('#f-criticality') as HTMLSelectElement;
    expect(select.value).toBe('high');
    select.value = '';
    select.dispatchEvent(new Event('change'));
    el.querySelector('form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(api.writes[0]).toEqual(['updateCi', '5', expect.objectContaining({ criticality: null, row_version: 1 }), expect.anything()]);
  });

  it('filters the list and shows the column', async () => {
    const api = new FakeApi();
    api.page = {
      items: [{ id: '1', name: 'svc', class: 'business_service', lifecycle: 'active', created_at: '', updated_at: '', criticality: 'critical' }],
      total: 1,
      limit: 50,
      offset: 0,
    };
    TestBed.configureTestingModule({ providers: providers(api) });
    const harness = await RouterTestingHarness.create();
    await harness.navigateByUrl('/?criticality=critical', CiList);
    await settled(harness.fixture);
    const el = harness.routeNativeElement as HTMLElement;
    expect(api.lastQuery).toEqual(expect.objectContaining({ criticality: ['critical'] }));
    expect(Array.from(el.querySelectorAll('th[scope=col]')).map((h) => h.textContent)).toContain('Criticality');
    expect(el.querySelector('tbody tr')?.textContent).toContain('Critical');
  });
});

describe('Owned items of a person or a team', () => {
  it('lists the items with role, criticality and the team it comes through', async () => {
    const api = new FakeApi();
    api.owned = [
      {
        id: 'k1',
        role: 'owner',
        role_label: 'Owner',
        ci: { id: '1', name: 'shop', class: 'application', class_label: 'Application', organization_id: 'o', organization_name: 'Retail', criticality: 'high' },
        via_team: null,
      },
      {
        id: 'k2',
        role: 'support_team',
        role_label: 'Support team',
        ci: { id: '2', name: 'cart', class: 'application', class_label: 'Application', organization_id: 'o', organization_name: 'Retail', criticality: null },
        via_team: { id: 't1', name: 'App Ops', active: true },
      },
    ];
    TestBed.configureTestingModule({ providers: providers(api) });
    const fixture = TestBed.createComponent(PartyContacts);
    fixture.componentRef.setInput('kind', 'person');
    fixture.componentRef.setInput('partyId', 'p1');
    await settled(fixture);
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('h2')?.textContent).toBe('Owned items');
    const rows = Array.from(el.querySelectorAll('tbody tr'));
    expect(rows[0].textContent).toContain('shop');
    expect(rows[0].textContent).toContain('High');
    expect(rows[1].textContent).toContain('through App Ops');
    expect(rows[1].textContent).toContain('Not set');
    expect(rows[1].querySelector('a[href="/teams/t1"]')).not.toBeNull();
  });

  it('says when there is nothing', async () => {
    const api = new FakeApi();
    TestBed.configureTestingModule({ providers: providers(api) });
    const fixture = TestBed.createComponent(PartyContacts);
    fixture.componentRef.setInput('kind', 'team');
    fixture.componentRef.setInput('partyId', 't1');
    await settled(fixture);
    expect((fixture.nativeElement as HTMLElement).textContent).toContain('This team has no role on any item.');
  });
});

describe('describeContactChange', () => {
  it('names the person or team of a removed contact', () => {
    const lines = describeContactChange({
      contact_id: 'k1',
      version: 3,
      op: 'D',
      at: '2026-12-05T10:00:00Z',
      diff: { deleted_at: [null, '2026-12-05T10:00:00Z'] },
      refs: { p1: 'Pat Sample' },
      change_set: { id: 3, actor: 'olga', reason: null, ticket_ref: null, request_id: null },
    });
    expect(lines).toEqual(['Contact removed', 'person or team: Pat Sample']);
  });
});
