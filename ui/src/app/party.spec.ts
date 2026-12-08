import { Type, computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import {
  Me,
  Membership,
  MembershipIn,
  Organization,
  OrganizationDetail,
  OrganizationIn,
  OrganizationNode,
  OrganizationPatch,
  PartyVersion,
  Person,
  PersonDetail,
  PersonIn,
  PersonPage,
  PersonPatch,
  TeamDetail,
  TeamPage,
} from './api';
import { ApiError, Change, PartyQuery } from './api.service';
import { Auth, WRITER_ROLES } from './auth';
import { OrganizationForm, subtree } from './organization-form';
import { OrganizationDetail as OrganizationPage } from './organization-detail';
import { Organizations } from './organizations';
import { describePartyChange, initiallyExpanded, mayChangeParties, organizationOptions, partySaveError, visibleRows } from './party';
import { PeopleList } from './party-lists';
import { PersonForm } from './person-form';
import { TeamDetail as TeamPage_ } from './team-detail';
import { FakeApi, providers, settled } from './testing';

const ROOT = 'o-root';
const IT = 'o-it';
const INFRA = 'o-infra';
const FIN = 'o-fin';

function node(id: string, name: string, parent: string | null, depth: number, children = 0): OrganizationNode {
  return { id, name, parent_id: parent, depth, active: true, children, teams: 1, people: 2 };
}

const TREE: OrganizationNode[] = [
  node(ROOT, 'Demo Group', null, 0, 2),
  node(FIN, 'Demo Finance', ROOT, 1),
  node(IT, 'Demo IT', ROOT, 1, 1),
  node(INFRA, 'Demo Infrastructure', IT, 2),
];

const STAMP = { row_version: 3, created_at: '2026-12-01T10:00:00Z', updated_at: '2026-12-02T10:00:00Z', external_id: null };

function person(id: string, name: string): PersonDetail {
  return {
    id,
    name,
    email: `${id}@demo.invalid`,
    username: null,
    keycloak_subject: null,
    organization_id: IT,
    manager_id: null,
    active: true,
    ...STAMP,
    organization: { id: IT, name: 'Demo IT', active: true },
    manager: null,
    teams: [],
    reports: [],
  };
}

/** FakeApi with the party endpoints. */
class PartyApi extends FakeApi {
  tree: OrganizationNode[] = TREE;
  org: OrganizationDetail = {
    id: IT,
    name: 'Demo IT',
    parent_id: ROOT,
    active: true,
    ...STAMP,
    ancestors: [{ id: ROOT, name: 'Demo Group', active: true }],
    children: [{ id: INFRA, name: 'Demo Infrastructure', active: true }],
    teams: [{ id: 't-1', name: 'Demo Linux team', active: true }],
    people_count: 2,
  };
  team: TeamDetail = {
    id: 't-1',
    name: 'Demo Linux team',
    organization_id: INFRA,
    active: true,
    ...STAMP,
    organization: { id: INFRA, name: 'Demo Infrastructure', active: true },
    members: [{ id: 'm-1', person: { id: 'p-ben', name: 'Ben Example', active: true }, role: 'lead', row_version: 2 }],
  };
  person: PersonDetail = person('p-ben', 'Ben Example');
  people: PersonPage = {
    items: [{ id: 'p-dan', name: 'Dan Testcase', email: 'dan@demo.invalid', active: true, organization: null }],
    total: 1,
    limit: 50,
    offset: 0,
  };
  peopleQueries: PartyQuery[] = [];

  organizationTree(): Promise<OrganizationNode[]> {
    return Promise.resolve(this.tree);
  }
  getOrganization(): Promise<OrganizationDetail> {
    return Promise.resolve(this.org);
  }
  getTeam(): Promise<TeamDetail> {
    return Promise.resolve(this.team);
  }
  getPerson(): Promise<PersonDetail> {
    return Promise.resolve(this.person);
  }
  listPeople(query: PartyQuery): Promise<PersonPage> {
    this.peopleQueries.push(query);
    return Promise.resolve(this.people);
  }
  listTeams(): Promise<TeamPage> {
    return Promise.resolve({ items: [], total: 0, limit: 50, offset: 0 });
  }
  partyHistory(): Promise<PartyVersion[]> {
    return Promise.resolve([]);
  }
  createOrganization(body: OrganizationIn, change: Change): Promise<Organization> {
    return this.party(['createOrganization', body, change], { ...this.org, id: 'o-new' });
  }
  updateOrganization(id: string, body: OrganizationPatch, change: Change): Promise<Organization> {
    return this.party(['updateOrganization', id, body, change], this.org);
  }
  addTeamMember(teamId: string, body: MembershipIn, change: Change): Promise<Membership> {
    return this.party(['addTeamMember', teamId, body, change], {
      id: 'm-2',
      team_id: teamId,
      person_id: body.person_id,
      role: body.role ?? 'member',
      row_version: 1,
      created_at: '',
      updated_at: '',
    });
  }
  removeTeamMember(teamId: string, personId: string, change: Change): Promise<void> {
    return this.party(['removeTeamMember', teamId, personId, change], undefined);
  }
  createPerson(body: PersonIn, change: Change): Promise<Person> {
    return this.party(['createPerson', body, change], { ...this.person, id: 'p-new' });
  }
  updatePerson(id: string, body: PersonPatch, change: Change): Promise<Person> {
    return this.party(['updatePerson', id, body, change], this.person);
  }

  private party<T>(call: unknown[], result: T): Promise<T> {
    this.writes.push(call);
    const error = this.writeError;
    this.writeError = null;
    return error ? Promise.reject(error) : Promise.resolve(result);
  }
}

/** An Auth stand-in: `null` roles means sign-in off. */
function fakeAuth(roles: string[] | null) {
  const user = signal<Me | null>(
    roles === null ? null : { auth_mode: 'oidc', subject: 's-1', preferred_username: 'ana', name: 'Ana Example', roles },
  );
  return {
    mode: signal(roles === null ? 'open' : 'oidc'),
    status: signal('ready'),
    user,
    error: signal<string | null>(null),
    canWrite: computed(() => roles === null || roles.some((r) => WRITER_ROLES.includes(r))),
    displayName: computed(() => user()?.name ?? ''),
    signOut: vi.fn(),
    signInAgain: vi.fn(),
  };
}

async function open<T>(api: PartyApi, url: string, component: Type<T>, roles: string[] | null = null) {
  localStorage.clear();
  TestBed.configureTestingModule({ providers: [...providers(api), { provide: Auth, useValue: fakeAuth(roles) }] });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl(url, component);
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

function key(el: Element, name: string): void {
  el.dispatchEvent(new KeyboardEvent('keydown', { key: name, bubbles: true, cancelable: true }));
}

function type(el: HTMLElement, selector: string, value: string): void {
  const input = el.querySelector(selector) as HTMLInputElement | HTMLSelectElement;
  input.value = value;
  input.dispatchEvent(new Event(input instanceof HTMLSelectElement ? 'change' : 'input'));
}

function treeNames(el: HTMLElement): string[] {
  return Array.from(el.querySelectorAll('[role=treeitem] a')).map((a) => a.textContent?.trim() ?? '');
}

describe('party helpers', () => {
  it('shows a node only when every ancestor is expanded, with its level and position', () => {
    expect(visibleRows(TREE, new Set()).map((r) => r.node.name)).toEqual(['Demo Group']);
    const rows = visibleRows(TREE, initiallyExpanded(TREE));
    expect(rows.map((r) => [r.node.name, r.level, r.position, r.siblings])).toEqual([
      ['Demo Group', 1, 1, 1],
      ['Demo Finance', 2, 1, 2],
      ['Demo IT', 2, 2, 2],
    ]);
    expect(rows[2].hasChildren && !rows[2].expanded).toBe(true);
    // An expanded node under a collapsed one stays hidden.
    expect(visibleRows(TREE, new Set([IT])).map((r) => r.node.name)).toEqual(['Demo Group']);
  });

  it('indents the organizations of a drop-down and leaves out a subtree when moving', () => {
    expect(organizationOptions(TREE)[3].label).toBe('  Demo Infrastructure');
    expect([...subtree(TREE, IT)]).toEqual([IT, INFRA]);
    expect([...subtree(TREE, FIN)]).toEqual([FIN]);
  });

  it('only administrators and importers change parties, everyone with sign-in off', () => {
    const auth = (roles: string[] | null) => fakeAuth(roles) as unknown as Auth;
    expect(mayChangeParties(auth(null))).toBe(true);
    expect(mayChangeParties(auth(['importer']))).toBe(true);
    expect(mayChangeParties(auth(['product-owner']))).toBe(false);
    expect(mayChangeParties(auth(['risk-manager']))).toBe(false);
  });

  it('describes a change with names instead of ids', () => {
    const version: PartyVersion = {
      entity: 'party',
      entity_id: 'p-1',
      version: 2,
      op: 'U',
      at: '2026-12-08T10:00:00Z',
      diff: { manager_id: [null, 'p-ada'], active: [true, false] },
      refs: { 'p-ada': 'Ada Sample' },
      change_set: { id: 1, actor: 'olga', reason: null, ticket_ref: null, request_id: null },
    };
    expect(describePartyChange(version)).toEqual(['Changed', 'Manager: — → Ada Sample', 'Active: yes → no']);
    expect(describePartyChange({ ...version, entity: 'team_member', op: 'I', diff: { team_id: [null, 't'], id: [null, 'x'] }, refs: { t: 'Linux' } })).toEqual([
      'Added to a team',
      'Team: Linux',
    ]);
  });

  it('tells a duplicate from a stale version', () => {
    expect(partySaveError(new ApiError(409, 'already exists'), 'The team', 'the name is taken.')).toBe('The team could not be saved: the name is taken.');
    expect(partySaveError(new ApiError(409, 'the team was changed by someone else: read it again'), 'The team', 'x')).toContain('changed by someone else');
  });
});

describe('Organizations page', () => {
  it('shows the tree and moves with the keyboard', async () => {
    const { harness, el } = await open(new PartyApi(), '/organizations', Organizations);
    expect(el.querySelector('[role=tree]')?.getAttribute('aria-label')).toBe('Organizations');
    expect(treeNames(el)).toEqual(['Demo Group', 'Demo Finance', 'Demo IT']);
    const items = () => Array.from(el.querySelectorAll<HTMLElement>('[role=treeitem]'));
    expect(items().map((i) => i.getAttribute('tabindex'))).toEqual(['0', '-1', '-1']);
    expect(items()[0].getAttribute('aria-expanded')).toBe('true');
    expect(items()[1].getAttribute('aria-expanded')).toBeNull(); // no children
    expect(items()[2].getAttribute('aria-level')).toBe('2');

    key(items()[0], 'End');
    await settled(harness.fixture);
    expect(items()[2].getAttribute('tabindex')).toBe('0');
    key(items()[2], 'ArrowRight'); // opens Demo IT
    await settled(harness.fixture);
    expect(treeNames(el)).toEqual(['Demo Group', 'Demo Finance', 'Demo IT', 'Demo Infrastructure']);
    expect(items()[2].getAttribute('aria-expanded')).toBe('true');
    key(items()[2], 'ArrowDown');
    await settled(harness.fixture);
    expect(items()[3].getAttribute('tabindex')).toBe('0');
    key(items()[3], 'ArrowLeft'); // to the parent
    await settled(harness.fixture);
    key(items()[2], 'ArrowLeft'); // closes it
    await settled(harness.fixture);
    expect(treeNames(el)).toEqual(['Demo Group', 'Demo Finance', 'Demo IT']);
    key(items()[2], 'Enter');
    await settled(harness.fixture);
    expect(TestBed.inject(Router).url).toBe(`/organizations/${IT}`);
  });

  it('hides write actions from users who may not change organizations', async () => {
    const { el } = await open(new PartyApi(), '/organizations', Organizations, ['product-owner']);
    expect(el.querySelector('[role=tree]')).not.toBeNull();
    expect(el.textContent).not.toContain('New organization');
  });

  it('shows write actions to importers', async () => {
    const { el } = await open(new PartyApi(), `/organizations/${IT}`, OrganizationPage, ['importer']);
    expect(el.textContent).toContain('Deactivate');
    expect(el.textContent).toContain('New team');
  });

  it('the organization page shows where it sits, its teams and people, without edits for readers', async () => {
    const { el } = await open(new PartyApi(), `/organizations/${IT}`, OrganizationPage, ['risk-manager']);
    expect(el.querySelector('h1')?.textContent).toContain('Demo IT');
    expect(el.querySelector('nav.crumbs')?.textContent).toContain('Demo Group');
    expect(el.textContent).toContain('Demo Linux team');
    expect(el.textContent).toContain('2 people');
    expect(el.textContent).not.toContain('Edit');
    expect(el.querySelector('button')).toBeNull();
  });
});

describe('Organization form', () => {
  it('creates an organization under the parent of the link', async () => {
    const api = new PartyApi();
    const { harness, el } = await open(api, `/organizations/new?parent=${IT}`, OrganizationForm);
    expect((el.querySelector('#o-parent') as HTMLSelectElement).value).toBe(IT);
    type(el, '#o-name', 'Demo Security');
    type(el, '#o-author', 'olga');
    el.querySelector('form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(api.writes[0]).toEqual(['createOrganization', { name: 'Demo Security', parent_id: IT, external_id: null }, { actor: 'olga', reason: '', ticket: '' }]);
    expect(TestBed.inject(Router).url).toBe('/organizations/o-new');
  });

  it('cannot move an organization under itself, and sends the version it read', async () => {
    const api = new PartyApi();
    const { harness, el } = await open(api, `/organizations/${IT}/edit`, OrganizationForm);
    const choices = Array.from(el.querySelectorAll('#o-parent option')).map((o) => (o as HTMLOptionElement).value);
    expect(choices).toEqual(['', ROOT, FIN]);
    type(el, '#o-parent', '');
    el.querySelector('form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(api.writes[0]).toEqual(['updateOrganization', IT, { parent_id: null, row_version: 3 }, { actor: '', reason: '', ticket: '' }]);
  });

  it('says when a sibling has the same name', async () => {
    const api = new PartyApi();
    const { harness, el } = await open(api, '/organizations/new', OrganizationForm);
    api.writeError = new ApiError(409, 'already exists');
    type(el, '#o-name', 'Demo IT');
    el.querySelector('form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(el.querySelector('[role=alert]')?.textContent).toContain('another organization has this name there');
  });
});

describe('Team page', () => {
  it('adds a member found by name and removes one', async () => {
    const api = new PartyApi();
    const { harness, el } = await open(api, '/teams/t-1', TeamPage_);
    expect(el.querySelector('table')?.textContent).toContain('Ben Example');
    expect(el.querySelector('table')?.textContent).toContain('Lead');
    type(el, '#m-person-search', 'dan');
    await new Promise((r) => setTimeout(r, 300));
    await settled(harness.fixture);
    expect(api.peopleQueries.at(-1)).toEqual({ q: 'dan', limit: 10 });
    const radio = Array.from(el.querySelectorAll<HTMLInputElement>('input[name=m-person]'))[0];
    expect(radio.parentElement?.textContent).toContain('Dan Testcase');
    radio.click();
    type(el, '#m-role', 'lead');
    el.querySelector('form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(api.writes[0]).toEqual(['addTeamMember', 't-1', { person_id: 'p-dan', role: 'lead' }, { actor: '', reason: '', ticket: '' }]);
    (el.querySelector('button[aria-label="Remove Ben Example"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(api.writes[1]).toEqual(['removeTeamMember', 't-1', 'p-ben', { actor: '', reason: '', ticket: '' }]);
  });

  it('keeps the chosen person as a checked choice after a new search', async () => {
    const api = new PartyApi();
    const { harness, el } = await open(api, '/teams/t-1', TeamPage_);
    type(el, '#m-person-search', 'dan');
    await new Promise((r) => setTimeout(r, 300));
    await settled(harness.fixture);
    Array.from(el.querySelectorAll<HTMLInputElement>('input[name=m-person]'))[0].click();
    await settled(harness.fixture);
    api.people = { items: [], total: 0, limit: 10, offset: 0 };
    type(el, '#m-person-search', 'nobody like this');
    await new Promise((r) => setTimeout(r, 300));
    await settled(harness.fixture);
    expect(el.textContent).toContain('Nobody matches.');
    const radios = Array.from(el.querySelectorAll<HTMLInputElement>('input[name=m-person]'));
    expect(radios.length).toBe(1);
    expect(radios[0].parentElement?.textContent).toContain('Dan Testcase');
    expect(radios[0].checked).toBe(true);
    el.querySelector('form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(api.writes[0]).toEqual(['addTeamMember', 't-1', { person_id: 'p-dan', role: 'member' }, { actor: '', reason: '', ticket: '' }]);
  });

  it('shows no member actions to a product owner', async () => {
    const { el } = await open(new PartyApi(), '/teams/t-1', TeamPage_, ['product-owner']);
    expect(el.textContent).toContain('Ben Example');
    expect(el.querySelector('button')).toBeNull();
    expect(el.textContent).not.toContain('Add a member');
  });
});

describe('Person form and people list', () => {
  it('edits only what changed', async () => {
    const api = new PartyApi();
    const { harness, el } = await open(api, '/people/p-ben/edit', PersonForm);
    expect((el.querySelector('#p-email') as HTMLInputElement).value).toBe('p-ben@demo.invalid');
    type(el, '#p-email', 'ben@demo.invalid');
    type(el, '#p-username', 'ben');
    el.querySelector('form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(api.writes[0]).toEqual(['updatePerson', 'p-ben', { email: 'ben@demo.invalid', username: 'ben', row_version: 3 }, { actor: '', reason: '', ticket: '' }]);
  });

  it('checks the name and the email before sending', async () => {
    const api = new PartyApi();
    const { harness, el } = await open(api, '/people/new', PersonForm);
    type(el, '#p-email', 'not an email');
    el.querySelector('form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(api.writes).toEqual([]);
    expect(el.textContent).toContain('Name is required.');
    expect(el.textContent).toContain('Enter an email address');
  });

  it('says when someone else changed the person first', async () => {
    const api = new PartyApi();
    const { harness, el } = await open(api, '/people/p-ben/edit', PersonForm);
    api.writeError = new ApiError(409, 'the person was changed by someone else: read it again');
    type(el, '#p-name', 'Ben Example-Sample');
    el.querySelector('form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(el.querySelector('[role=alert]')?.textContent).toContain('changed by someone else');
  });

  it('searches people by name, keeps the organization of the link, and hides New person from readers', async () => {
    const api = new PartyApi();
    const { el } = await open(api, `/people?q=dan&organization=${IT}`, PeopleList, ['rssi']);
    expect(api.peopleQueries[0]).toEqual({ q: 'dan', organization: IT, include_inactive: undefined, limit: 50, offset: 0 });
    expect(el.querySelector('tbody')?.textContent).toContain('Dan Testcase');
    expect(el.textContent).toContain('Only one organization is shown.');
    expect(el.textContent).not.toContain('New person');
  });
});
