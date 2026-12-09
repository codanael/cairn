import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { AccessChange, ClassRights, Grant, GrantIn, Me, MyOrganizations, OrganizationNode, WriteScope } from './api';
import { ApiError, Change } from './api.service';
import { AccessPage, accessChangeText, overseers } from './access-page';
import { Auth, WRITER_ROLES } from './auth';
import { Rights } from './rights';
import { FakeApi, ci, providers, settled } from './testing';

/** Write access per organization (ADR 0017, step 2): the scope of the user, the CI screens and the access page. */

function fakeAuth(roles: string[] | null) {
  const user = signal<Me | null>(
    roles === null ? null : { auth_mode: 'oidc', subject: 's-1', preferred_username: 'rita', name: 'Rita Retail', roles },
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

function node(id: string, name: string, parent: string | null, depth: number): OrganizationNode {
  return { id, name, parent_id: parent, depth, active: true, children: 0, teams: 0, people: 0 };
}

function grant(id: string, who: string, org: string, level: Grant['level'], kind: 'person' | 'team' = 'person'): Grant {
  return {
    id,
    grantee: { kind, id: `p-${who}`, name: who, active: true },
    subject: null,
    organization: { id: org.toLowerCase(), name: org, active: true },
    level,
    row_version: 1,
    created_at: '2026-12-08T10:00:00Z',
    updated_at: '2026-12-08T10:00:00Z',
  };
}

/** A unit user of Retail (and Shop under it) who reads the shared IT. */
const RETAIL: MyOrganizations = {
  checked: true,
  all: false,
  default_organization_id: 'r',
  organizations: [
    { id: 'it', name: 'IT', level: 'read', granted: false, shared_read: true },
    { id: 'r', name: 'Retail', level: 'write', granted: true, shared_read: false },
    { id: 's', name: 'Shop', level: 'write', granted: false, shared_read: false },
  ],
};

class ScopeApi extends FakeApi {
  mine: MyOrganizations | ApiError = RETAIL;
  tree = [node('g', 'Group', null, 0), node('it', 'IT', 'g', 1), node('r', 'Retail', 'g', 1), node('s', 'Shop', 'r', 2), node('h', 'Health', 'g', 1)];
  stored: Grant[] = [grant('1', 'Olga', 'Retail', 'overseer'), grant('2', 'Olga', 'Health', 'overseer'), grant('3', 'Rita', 'Retail', 'write')];
  scope: WriteScope = { checked: false };
  changes: AccessChange[] = [];
  created: GrantIn[] = [];
  levels: [string, string, number][] = [];
  levelChanges: Change[] = [];
  removed: string[] = [];
  removeChanges: Change[] = [];
  refuse: ApiError | null = null;
  switched: boolean[] = [];

  myRights(): Promise<ClassRights[]> {
    return Promise.resolve([{ class: 'application', actions: ['create', 'update', 'delete', 'link', 'import'] }]);
  }
  myOrganizations(): Promise<MyOrganizations> {
    return this.mine instanceof ApiError ? Promise.reject(this.mine) : Promise.resolve(this.mine);
  }
  organizationTree(): Promise<OrganizationNode[]> {
    return Promise.resolve(this.tree);
  }
  grants(): Promise<Grant[]> {
    return Promise.resolve(this.stored);
  }
  writeScope(): Promise<WriteScope> {
    return Promise.resolve(this.scope);
  }
  setWriteScope(checked: boolean): Promise<WriteScope> {
    this.switched.push(checked);
    this.scope = { checked };
    return Promise.resolve(this.scope);
  }
  grantHistory(): Promise<AccessChange[]> {
    return Promise.resolve(this.changes);
  }
  createGrant(body: GrantIn, change: Change): Promise<Grant> {
    void change;
    this.created.push(body);
    return Promise.resolve(grant('9', 'New', 'Health', body.level));
  }
  setGrantLevel(id: string, level: string, rowVersion: number, change: Change): Promise<Grant> {
    if (this.refuse) {
      return Promise.reject(this.refuse);
    }
    this.levels.push([id, level, rowVersion]);
    this.levelChanges.push(change);
    return Promise.resolve(this.stored[0]);
  }
  removeGrant(id: string, change: Change): Promise<void> {
    if (this.refuse) {
      return Promise.reject(this.refuse);
    }
    this.removed.push(id);
    this.removeChanges.push(change);
    return Promise.resolve();
  }
}

function setUp(roles: string[] | null, api = new ScopeApi()) {
  localStorage.clear();
  TestBed.configureTestingModule({ providers: [...providers(api), { provide: Auth, useValue: fakeAuth(roles) }] });
  return api;
}

function owned(id: string, name: string, org: string) {
  return { ...ci(id, name, 'application'), organization_id: org, organization_name: org };
}

function text(el: Element | null): string {
  return (el?.textContent ?? '').replace(/\s+/g, ' ');
}

function count(el: Element, tag: 'a' | 'button', name: string): number {
  return Array.from(el.querySelectorAll(tag)).filter((x) => x.textContent?.trim() === name).length;
}

function type(form: Element, selector: string, value: string): void {
  const input = form.querySelector<HTMLInputElement>(selector)!;
  input.value = value;
  input.dispatchEvent(new Event('input'));
}

async function flush(): Promise<void> {
  TestBed.tick();
  await new Promise((r) => setTimeout(r));
}

describe('the write scope of the user', () => {
  it('allows only the organizations a grant covers', async () => {
    setUp(['product-owner']);
    const rights = TestBed.inject(Rights);
    await flush();
    expect(rights.canWriteOrg('r')).toBe(true);
    expect(rights.canWriteOrg('s')).toBe(true);
    expect(rights.canWriteOrg('it')).toBe(false); // read only
    expect(rights.canWriteOrg('h')).toBe(false);
    expect(rights.canWriteOrg()).toBe(true);
    expect(rights.writableOrganizations()?.map((o) => o.id)).toEqual(['r', 's']);
    expect(rights.defaultOrganization()).toBe('r');
  });

  it('has no limit with sign-in off, for an administrator, or when the scope cannot be read', async () => {
    setUp(null);
    expect(TestBed.inject(Rights).canWriteOrg('h')).toBe(true);
    TestBed.resetTestingModule();

    const api = new ScopeApi();
    api.mine = { ...RETAIL, all: true, default_organization_id: null };
    setUp(['admin'], api);
    let rights = TestBed.inject(Rights);
    await flush();
    expect(rights.canWriteOrg('h')).toBe(true);
    expect(rights.writableOrganizations()).toBeNull();
    TestBed.resetTestingModule();

    const down = new ScopeApi();
    down.mine = new ApiError(503, 'down');
    setUp(['product-owner'], down);
    rights = TestBed.inject(Rights);
    await flush();
    expect(rights.canWriteOrg('h')).toBe(true); // the API decides
  });

  it('a user without any write grant sees no way to create or import', async () => {
    const api = new ScopeApi();
    api.mine = { ...RETAIL, default_organization_id: null, organizations: [RETAIL.organizations[0]] };
    setUp(['product-owner'], api);
    const harness = await RouterTestingHarness.create('/');
    await settled(harness.fixture);
    const page = harness.routeNativeElement as HTMLElement;
    expect(text(page)).not.toContain('New configuration item');
    expect(text(page)).not.toContain('Import from a CSV file');
  });
});

describe('CI screens follow the write scope', () => {
  it('shows Edit and Delete on an item of Retail, not on one of Health', async () => {
    const api = setUp(['product-owner']);
    api.ci = owned('1', 'app-retail', 'r');
    const harness = await RouterTestingHarness.create('/cis/1');
    await settled(harness.fixture);
    const page = harness.routeNativeElement as HTMLElement;
    expect(count(page, 'a', 'Edit')).toBe(1);
    expect(count(page, 'button', 'Delete')).toBe(1);

    api.ci = owned('2', 'app-health', 'h');
    await harness.navigateByUrl('/cis/2');
    await settled(harness.fixture);
    expect(page.querySelector('h1')?.textContent).toBe('app-health');
    expect(count(page, 'a', 'Edit')).toBe(0);
    expect(count(page, 'button', 'Delete')).toBe(0);

    await harness.navigateByUrl('/cis/2/edit');
    await settled(harness.fixture);
    expect(TestBed.inject(Router).url).toBe('/cis/2');
  });

  it('the form offers only the organizations the user may write, the only grant first', async () => {
    const api = setUp(['product-owner']);
    const harness = await RouterTestingHarness.create('/cis/new?class=application');
    await settled(harness.fixture);
    await flush();
    await settled(harness.fixture);
    const page = harness.routeNativeElement as HTMLElement;
    const select = page.querySelector<HTMLSelectElement>('#f-organization')!;
    const options = Array.from(select.options).map((o) => o.textContent?.trim());
    expect(options).toEqual(['Choose an organization', 'Retail', 'Shop']);
    expect(select.value).toBe('r');
    expect(text(page)).not.toContain('The default organization');

    (page.querySelector('#f-name') as HTMLInputElement).value = 'app-new';
    page.querySelector('#f-name')!.dispatchEvent(new Event('input'));
    page.querySelector<HTMLButtonElement>('button[type=submit]')!.click();
    await settled(harness.fixture);
    expect(api.writes[0][1]).toEqual(expect.objectContaining({ organization_id: 'r' }));
  });

  it('asks an overseer of several organizations to choose', async () => {
    const api = new ScopeApi();
    api.mine = {
      ...RETAIL,
      default_organization_id: null,
      organizations: [...RETAIL.organizations, { id: 'h', name: 'Health', level: 'overseer', granted: true, shared_read: false }],
    };
    setUp(['product-owner'], api);
    const harness = await RouterTestingHarness.create('/cis/new?class=application');
    await settled(harness.fixture);
    await flush();
    await settled(harness.fixture);
    const page = harness.routeNativeElement as HTMLElement;
    const select = page.querySelector<HTMLSelectElement>('#f-organization')!;
    expect(Array.from(select.options).map((o) => o.value)).toEqual(['', 'r', 's', 'h']);
    expect(select.value).toBe('');
    (page.querySelector('#f-name') as HTMLInputElement).value = 'app-new';
    page.querySelector('#f-name')!.dispatchEvent(new Event('input'));
    page.querySelector<HTMLButtonElement>('button[type=submit]')!.click();
    await settled(harness.fixture);
    expect(api.writes.length).toBe(0);
    expect(page.querySelector('#e-organization')?.textContent).toContain('Choose an organization.');
    expect(select.getAttribute('aria-invalid')).toBe('true');
  });
});

describe('the access page', () => {
  it('groups the overseers and words the changes', () => {
    const api = new ScopeApi();
    expect(overseers(api.stored)).toEqual([
      { grantee: api.stored[0].grantee, organizations: ['Health', 'Retail'] },
    ]);
    const base: AccessChange = {
      at: '2026-12-08T10:00:00Z',
      kind: 'grant',
      grantee: api.stored[0].grantee,
      organization: api.stored[0].organization,
      old_level: null,
      new_level: 'write',
      checked: null,
      actor: 'ada',
      actor_subject: 'sub-ada',
      reason: null,
    };
    expect(accessChangeText(base)).toBe('Given: Write');
    expect(accessChangeText({ ...base, old_level: 'write', new_level: 'overseer' })).toBe('Write → Overseer');
    expect(accessChangeText({ ...base, old_level: 'read', new_level: null })).toBe('Removed: Read');
    expect(accessChangeText({ ...base, kind: 'switch', checked: true })).toBe('Check turned on');
  });

  it('lets an administrator give, change and remove access and turn the check on', async () => {
    const api = setUp(['admin']);
    api.mine = { ...RETAIL, all: true, default_organization_id: null };
    const fixture = TestBed.createComponent(AccessPage);
    await settled(fixture);
    const page = fixture.nativeElement as HTMLElement;
    expect(page.querySelector('h1')?.textContent).toBe('Access by organization');
    const overseerRow = Array.from(page.querySelectorAll('tr')).find((r) => r.textContent?.includes('Health, Retail'));
    expect(text(overseerRow ?? null)).toContain('Olga');

    page.querySelector<HTMLButtonElement>('.actions button')!.click();
    await settled(fixture);
    expect(api.switched).toEqual([true]);
    expect(text(page)).toContain('On: people change only the items');

    const level = page.querySelector<HTMLSelectElement>('select[aria-label="Access of Rita to Retail"]')!;
    level.value = 'overseer';
    level.dispatchEvent(new Event('change'));
    await settled(fixture);
    expect(api.levels).toEqual([]); // nothing is saved before the confirmation
    const confirmLevel = page.querySelector<HTMLFormElement>('form[aria-labelledby="change-3"]')!;
    expect(text(confirmLevel)).toContain('Change the access of Rita to Retail from Write to Overseer?');
    type(confirmLevel, '#lv-reason', 'Rita oversees Retail');
    confirmLevel.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(api.levels).toEqual([['3', 'overseer', 1]]);
    expect(api.levelChanges[0].reason).toBe('Rita oversees Retail');
    expect(page.querySelector('form[aria-labelledby="change-3"]')).toBeNull();

    page.querySelector<HTMLButtonElement>('button[aria-label="Remove the access of Rita to Retail"]')!.click();
    await settled(fixture);
    expect(api.removed).toEqual([]);
    const confirmRemove = page.querySelector<HTMLFormElement>('form[aria-labelledby="unset-3"]')!;
    expect(text(confirmRemove)).toContain('Remove the access of Rita to Retail?');
    type(confirmRemove, '#rm-reason', 'Rita left');
    type(confirmRemove, '#rm-ticket', 'CHG-7');
    confirmRemove.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(api.removed).toEqual(['3']);
    expect(api.removeChanges[0]).toEqual(expect.objectContaining({ reason: 'Rita left', ticket: 'CHG-7' }));
    // The "Give access" form keeps its own, empty fields.
    expect(page.querySelector<HTMLInputElement>('#g-reason')!.value).toBe('');

    const kind = page.querySelector<HTMLSelectElement>('#g-kind')!;
    kind.value = 'machine';
    kind.dispatchEvent(new Event('change'));
    await settled(fixture);
    const subject = page.querySelector<HTMLInputElement>('#g-subject')!;
    subject.value = 'sub-importer';
    subject.dispatchEvent(new Event('input'));
    const org = page.querySelector<HTMLSelectElement>('#g-org')!;
    org.value = 'g';
    org.dispatchEvent(new Event('change'));
    page.querySelector<HTMLFormElement>('form.edit')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(api.created).toEqual([{ subject: 'sub-importer', organization_id: 'g', level: 'write' }]);
    expect(text(page)).toContain('The access is given.');
  });

  it('puts the select back to the stored level when a change is refused or cancelled', async () => {
    const api = setUp(['admin']);
    const fixture = TestBed.createComponent(AccessPage);
    await settled(fixture);
    const page = fixture.nativeElement as HTMLElement;
    const select = () => page.querySelector<HTMLSelectElement>('select[aria-label="Access of Rita to Retail"]')!;

    select().value = 'read';
    select().dispatchEvent(new Event('change'));
    await settled(fixture);
    page.querySelector<HTMLFormElement>('form[aria-labelledby="change-3"] button[type=button]')!.click();
    await settled(fixture);
    expect(page.querySelector('form[aria-labelledby="change-3"]')).toBeNull();
    expect(select().value).toBe('write');

    api.refuse = new ApiError(403, 'only an administrator can change access by organization');
    select().value = 'overseer';
    select().dispatchEvent(new Event('change'));
    await settled(fixture);
    page.querySelector<HTMLFormElement>('form[aria-labelledby="change-3"]')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(page.querySelector('[role=alert]')?.textContent).toBeTruthy();
    expect(page.querySelector('form[aria-labelledby="change-3"]')).toBeNull();
    expect(select().value).toBe('write');
    expect(api.levels).toEqual([]);
  });

  it('keeps the removal form open with the error when the removal is refused', async () => {
    const api = setUp(['admin']);
    api.refuse = new ApiError(403, 'only an administrator can change access by organization');
    const fixture = TestBed.createComponent(AccessPage);
    await settled(fixture);
    const page = fixture.nativeElement as HTMLElement;
    page.querySelector<HTMLButtonElement>('button[aria-label="Remove the access of Rita to Retail"]')!.click();
    await settled(fixture);
    const form = page.querySelector<HTMLFormElement>('form[aria-labelledby="unset-3"]')!;
    form.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(form.querySelector('[role=alert]')?.textContent).toBeTruthy();
    expect(api.removed).toEqual([]);
    form.querySelector<HTMLButtonElement>('button[type=button]')!.click();
    await settled(fixture);
    expect(page.querySelector('form[aria-labelledby="unset-3"]')).toBeNull();
  });

  it('asks for a person before giving access', async () => {
    const api = setUp(['admin']);
    const fixture = TestBed.createComponent(AccessPage);
    await settled(fixture);
    const page = fixture.nativeElement as HTMLElement;
    page.querySelector<HTMLFormElement>('form.edit')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(page.querySelector('[role=alert]')?.textContent).toContain('Choose a person.');
    expect(api.created).toEqual([]);
  });

  it('shows the access read-only to other roles', async () => {
    setUp(['risk-manager']);
    const fixture = TestBed.createComponent(AccessPage);
    await settled(fixture);
    const page = fixture.nativeElement as HTMLElement;
    expect(page.querySelectorAll('select').length).toBe(0);
    expect(count(page, 'button', 'Give access')).toBe(0);
    expect(text(page)).toContain('Overseer');
    expect(text(page)).toContain('Off: everyone whose role allows a change');
  });
});

describe('the person page', () => {
  it('says which organizations a person oversees', async () => {
    const api = new ScopeApi();
    const person = {
      id: 'p-Olga',
      name: 'Olga',
      email: null,
      username: null,
      keycloak_subject: null,
      external_id: null,
      organization_id: null,
      manager_id: null,
      active: true,
      row_version: 1,
      created_at: '2026-12-08T10:00:00Z',
      updated_at: '2026-12-08T10:00:00Z',
      organization: null,
      manager: null,
      teams: [],
      reports: [],
    };
    Object.assign(api, { getPerson: () => Promise.resolve(person), partyHistory: () => Promise.resolve([]) });
    setUp(['risk-manager'], api);
    const harness = await RouterTestingHarness.create('/people/p-Olga');
    await settled(harness.fixture);
    expect(text(harness.routeNativeElement as HTMLElement)).toMatch(/Overseer of\s*Health, Retail/);
  });
});
