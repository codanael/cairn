import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { convertToParamMap } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { ClassRights, Grant, GrantIn, Me, MetaClass, Metamodel, MetamodelChange, OrganizationNode, ReadScope, WriteScope } from './api';
import { Change } from './api.service';
import { AccessPage, LEVEL_HELP } from './access-page';
import { filtersOf, queryOf } from './api-log';
import { Auth, WRITER_ROLES } from './auth';
import { isClassTab, modelTabToShow } from './data-model-logic';
import { switchesOff } from './home-platform';
import { ATTENTION, defaultJobState, jobStateOf, stateText } from './jobs';
import { branches, ownRightsBelow, ownRightsText, shownClasses } from './rights-page';
import { FakeApi, providers, settled } from './testing';

// The Administration pages (UX plan step U17): Access as a task, Rights folded, Data model tabs, Jobs "failed or
// late", the API log of one item, and the switches of access on the Home of an administrator.

function fakeAuth(roles: string[] | null) {
  const user = signal<Me | null>(roles === null ? null : { auth_mode: 'oidc', subject: 's-1', preferred_username: 'ada', name: 'Ada', roles });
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

function text(el: Element | null): string {
  return (el?.textContent ?? '').replace(/\s+/g, ' ');
}

function cls(code: string, parent: string | null, depth: number): MetaClass {
  return { code, label: code.charAt(0).toUpperCase() + code.slice(1), parent, description: null, is_abstract: false, deprecated: false, depth, items: 0, attributes: [] };
}

describe('Jobs: failed or late by default', () => {
  it('opens on "failed or late" for an administrator and Data care, on every job for the others', () => {
    expect(defaultJobState(['administrator'])).toBe(ATTENTION);
    expect(defaultJobState(['data-care'])).toBe(ATTENTION);
    expect(defaultJobState(['everything'])).toBe('all');
    expect(defaultJobState(['reader'])).toBe('all');
  });

  it('reads the state of the address, else the default', () => {
    expect(jobStateOf(convertToParamMap({}), ATTENTION)).toBe(ATTENTION);
    expect(jobStateOf(convertToParamMap({ state: 'all' }), ATTENTION)).toBe('all');
    expect(jobStateOf(convertToParamMap({ state: 'failed' }), ATTENTION)).toBe('failed');
    expect(jobStateOf(convertToParamMap({ state: 'nonsense' }), 'all')).toBe('all');
  });

  it('says that a job is late', () => {
    expect(stateText({ state: 'queued', error: null, late: true })).toBe('Waiting, late');
    expect(stateText({ state: 'running', error: null, late: false })).toBe('Running');
  });
});

describe('Rights by role: folded classes', () => {
  const classes = [cls('ci', null, 0), cls('host', 'ci', 1), cls('server', 'host', 2), cls('blade', 'server', 3), cls('application', 'ci', 1)];

  it('shows the top level, and the subclasses of the open branches only', () => {
    expect(shownClasses(classes, new Set()).map((c) => c.code)).toEqual(['ci', 'host', 'application']);
    expect(shownClasses(classes, new Set(['host'])).map((c) => c.code)).toEqual(['ci', 'host', 'server', 'application']);
    // A subclass of a closed branch stays hidden, even when its own class is open.
    expect(shownClasses(classes, new Set(['server'])).map((c) => c.code)).toEqual(['ci', 'host', 'application']);
    expect(shownClasses(classes, new Set(['host', 'server'])).map((c) => c.code)).toEqual(['ci', 'host', 'server', 'blade', 'application']);
  });

  it('knows the classes that have subclasses to open', () => {
    expect([...branches(classes)].sort()).toEqual(['host', 'server']);
  });

  it('counts the own rights of a role under a folded branch, not on the class itself', () => {
    const parents = new Map(classes.map((c) => [c.code, c.parent]));
    const draft = new Map([
      ['importer|host|update', true],
      ['importer|server|update', false],
      ['importer|blade|create', true],
      ['admin|blade|create', true],
      ['importer|application|create', true],
    ]);
    expect(ownRightsBelow(draft, parents, 'importer', 'host')).toBe(2);
    expect(ownRightsBelow(draft, parents, 'importer', 'server')).toBe(1);
    expect(ownRightsBelow(draft, parents, 'admin', 'host')).toBe(1);
    expect(ownRightsBelow(draft, parents, 'importer', 'blade')).toBe(0);
    expect(ownRightsText(1)).toBe('1 own right below');
    expect(ownRightsText(2)).toBe('2 own rights below');
  });
});

describe('Data model: tabs', () => {
  it('opens the tab of the address, of an old fragment link, else Classes', () => {
    expect(modelTabToShow('types', null)).toBe('types');
    expect(modelTabToShow(null, 'rel-types')).toBe('types');
    expect(modelTabToShow(undefined, 'relationship-types')).toBe('types');
    expect(modelTabToShow(undefined, 'changes')).toBe('changes');
    expect(modelTabToShow(undefined, 'attributes')).toBe('attributes');
    expect(modelTabToShow(undefined, 'rules')).toBe('rules');
    expect(modelTabToShow(undefined, 'lifecycle')).toBe('classes');
    expect(modelTabToShow('nonsense', 'nothing')).toBe('classes');
    expect(isClassTab('rules')).toBe(true);
    expect(isClassTab('types')).toBe(false);
  });

  class ModelApi extends FakeApi {
    myRights(): Promise<ClassRights[]> {
      return Promise.resolve([]);
    }
    myOrganizations() {
      return Promise.resolve({ checked: false, all: true, default_organization_id: null, organizations: [] });
    }
    metamodel(): Promise<Metamodel> {
      return Promise.resolve({
        version: 1,
        classes: [cls('ci', null, 0), cls('server', 'ci', 1)],
        rel_types: [{ code: 'runs_on', forward_label: 'runs on', reverse_label: 'hosts', impact_flows: 'to_source', provider_mode: 'any_of', is_symmetric: false, is_containment: false, relationships: 0 }],
        rel_rules: [],
      });
    }
    metamodelHistory(): Promise<MetamodelChange[]> {
      return Promise.resolve([]);
    }
  }

  async function open(url: string) {
    TestBed.configureTestingModule({ providers: [...providers(new ModelApi()), { provide: Auth, useValue: fakeAuth(['admin']) }] });
    const harness = await RouterTestingHarness.create(url);
    await settled(harness.fixture);
    await settled(harness.fixture);
    return harness.routeNativeElement as HTMLElement;
  }

  it('puts each "Add" button in its own tab, with the tree only on the tabs of one class', async () => {
    let page = await open('/data-model?class=server');
    const tabs = page.querySelector('nav[aria-label="Parts of the data model"]')!;
    expect(Array.from(tabs.querySelectorAll('a')).map((a) => a.textContent?.trim())).toEqual(['Classes', 'Attributes', 'Relationship types', 'Relationship rules', 'Recent changes']);
    expect(tabs.querySelector('a[aria-current=page]')?.textContent?.trim()).toBe('Classes');
    expect(page.querySelector('nav[aria-label="Classes"]')).not.toBeNull();
    expect(text(page)).toContain('Add a class under it');
    expect(text(page)).not.toContain('Add an attribute');
    expect(text(page)).not.toContain('Add a relationship type');

    TestBed.resetTestingModule();
    page = await open('/data-model#rel-types');
    expect(page.querySelector('nav[aria-label="Classes"]')).toBeNull();
    expect(page.querySelector('#rel-types + table')).not.toBeNull();
    expect(text(page)).toContain('Add a relationship type');
    expect(text(page)).not.toContain('Add a class under it');
  });
});

describe('API log: the calls on one item', () => {
  it('reads the item of the address and asks for its calls', () => {
    const id = '0193b6e0-0000-7000-8000-000000000001';
    const f = filtersOf(convertToParamMap({ ci: id }));
    expect(f.ci).toBe(id);
    expect(queryOf(f).ci_id).toBe(id);
    expect(filtersOf(convertToParamMap({ ci: 'not-an-id' })).ci).toBeUndefined();
  });
});

describe('Home of an administrator: the switches of access', () => {
  it('names each switch that is off, and nothing when both are on', () => {
    expect(switchesOff(true, true)).toEqual([]);
    expect(switchesOff(false, false).length).toBe(2);
    expect(switchesOff(true, false)).toEqual(['Reading by organization is off: everyone sees every item.']);
  });
});

describe('Access by organization: give access in 3 picks', () => {
  class GrantApi extends FakeApi {
    created: GrantIn[] = [];
    myRights(): Promise<ClassRights[]> {
      return Promise.resolve([]);
    }
    myOrganizations() {
      return Promise.resolve({ checked: false, all: true, default_organization_id: null, organizations: [] });
    }
    organizationTree(): Promise<OrganizationNode[]> {
      return Promise.resolve([{ id: 'r', name: 'Retail', parent_id: null, depth: 0, active: true, children: 0, teams: 0, people: 0 }]);
    }
    grants(): Promise<Grant[]> {
      return Promise.resolve([]);
    }
    writeScope(): Promise<WriteScope> {
      return Promise.resolve({ checked: false });
    }
    readScope(): Promise<ReadScope> {
      return Promise.resolve({ checked: false });
    }
    grantHistory() {
      return Promise.resolve([]);
    }
    createGrant(body: GrantIn, change: Change): Promise<Grant> {
      void change;
      this.created.push(body);
      return Promise.reject(new Error('not needed'));
    }
    switches: [string, boolean, Change][] = [];
    setWriteScope(checked: boolean, change: Change): Promise<WriteScope> {
      this.switches.push(['write', checked, change]);
      return Promise.resolve({ checked });
    }
  }

  it('opens on the task, the levels each with one line, and the set-up last with the state of each switch', async () => {
    const api = new GrantApi();
    TestBed.configureTestingModule({ providers: [...providers(api), { provide: Auth, useValue: fakeAuth(['admin']) }] });
    const fixture = TestBed.createComponent(AccessPage);
    await settled(fixture);
    await settled(fixture);
    const page = fixture.nativeElement as HTMLElement;
    const sections = Array.from(page.querySelectorAll('section[id]')).map((s) => s.id);
    expect(sections[0]).toBe('give-access');
    expect(sections[sections.length - 1]).toBe('set-up');
    const levels = Array.from(page.querySelectorAll<HTMLInputElement>('input[name="g-level"]'));
    expect(levels.map((l) => l.value)).toEqual(['read', 'write', 'overseer']);
    expect(levels.find((l) => l.checked)?.value).toBe('write');
    for (const l of levels) {
      expect(text(l.closest('label'))).toContain(LEVEL_HELP[l.value as Grant['level']]);
    }
    expect(text(page.querySelector('#set-up'))).toContain('Check of changes: off');
    expect(text(page.querySelector('#set-up'))).toContain('Reading by organization: off');

    // The level is the third pick.
    levels[0].click();
    await settled(fixture);
    (page.querySelector('#g-org') as HTMLSelectElement).value = 'r';
    page.querySelector('#g-org')!.dispatchEvent(new Event('change'));
    (page.querySelector('#g-kind') as HTMLSelectElement).value = 'machine';
    page.querySelector('#g-kind')!.dispatchEvent(new Event('change'));
    await settled(fixture);
    const subject = page.querySelector<HTMLInputElement>('#g-subject')!;
    subject.value = 'sub-importer';
    subject.dispatchEvent(new Event('input'));
    page.querySelector<HTMLFormElement>('#give-access form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(api.created).toEqual([{ subject: 'sub-importer', organization_id: 'r', level: 'read' }]);
  });

  it('gives the switches of the set-up their own reason and ticket, not those of "Give access"', async () => {
    const api = new GrantApi();
    TestBed.configureTestingModule({ providers: [...providers(api), { provide: Auth, useValue: fakeAuth(['admin']) }] });
    const fixture = TestBed.createComponent(AccessPage);
    await settled(fixture);
    await settled(fixture);
    const page = fixture.nativeElement as HTMLElement;
    const setUp = page.querySelector('#set-up')!;
    const type = (selector: string, value: string) => {
      const input = page.querySelector<HTMLInputElement>(selector)!;
      input.value = value;
      input.dispatchEvent(new Event('input'));
    };
    type('#g-reason', 'for the grant');
    type('#su-reason', 'grants are ready');
    type('#su-ticket', 'CHG-9');
    await settled(fixture);
    expect(setUp.querySelector('#su-reason')).not.toBeNull();
    expect(text(setUp)).toContain('The reason and the ticket go with the next switch you turn');
    Array.from(setUp.querySelectorAll('button')).find((b) => b.textContent?.trim() === 'Turn the check on')!.click();
    await settled(fixture);
    expect(api.switches).toEqual([['write', true, expect.objectContaining({ reason: 'grants are ready', ticket: 'CHG-9' })]]);
    // The set-up fields are emptied; the form "Give access" keeps its own.
    expect(page.querySelector<HTMLInputElement>('#su-reason')!.value).toBe('');
    expect(page.querySelector<HTMLInputElement>('#g-reason')!.value).toBe('for the grant');
  });
});
