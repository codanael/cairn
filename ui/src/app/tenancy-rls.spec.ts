import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import {
  AccessChange,
  ClassRights,
  Grant,
  Me,
  MyOrganizations,
  OrganizationNode,
  ReadScope,
  WriteScope,
} from './api';
import { AccessPage, accessChangeText } from './access-page';
import { Auth, WRITER_ROLES } from './auth';
import { FakeApi, providers, settled } from './testing';

/** Reading by organization (ADR 0017, step 3): the switch on the access page and its history. */

function fakeAuth(roles: string[]) {
  const user = signal<Me | null>({
    auth_mode: 'oidc',
    subject: 's-1',
    preferred_username: 'ada',
    name: 'Ada Admin',
    roles,
  });
  return {
    mode: signal('oidc'),
    status: signal('ready'),
    user,
    error: signal<string | null>(null),
    canWrite: computed(() => roles.some((r) => WRITER_ROLES.includes(r))),
    displayName: computed(() => user()?.name ?? ''),
    signOut: vi.fn(),
    signInAgain: vi.fn(),
  };
}

class ReadScopeApi extends FakeApi {
  writeState: WriteScope = { checked: true };
  read: ReadScope = { checked: false };
  readSwitched: boolean[] = [];

  myRights(): Promise<ClassRights[]> {
    return Promise.resolve([
      {
        class: 'application',
        actions: ['create', 'update', 'delete', 'link', 'import'],
      },
    ]);
  }
  myOrganizations(): Promise<MyOrganizations> {
    return Promise.resolve({
      checked: true,
      all: true,
      default_organization_id: null,
      organizations: [],
    });
  }
  organizationTree(): Promise<OrganizationNode[]> {
    return Promise.resolve([]);
  }
  grants(): Promise<Grant[]> {
    return Promise.resolve([]);
  }
  writeScope(): Promise<WriteScope> {
    return Promise.resolve(this.writeState);
  }
  readScope(): Promise<ReadScope> {
    return Promise.resolve(this.read);
  }
  setReadScope(checked: boolean): Promise<ReadScope> {
    this.readSwitched.push(checked);
    this.read = { checked };
    return Promise.resolve(this.read);
  }
  grantHistory(): Promise<AccessChange[]> {
    return Promise.resolve([]);
  }
}

function setUp(roles: string[], api = new ReadScopeApi()) {
  localStorage.clear();
  TestBed.configureTestingModule({
    providers: [
      ...providers(api),
      { provide: Auth, useValue: fakeAuth(roles) },
    ],
  });
  return api;
}

function text(el: Element | null): string {
  return (el?.textContent ?? '').replace(/\s+/g, ' ');
}

function button(
  page: HTMLElement,
  name: string,
): HTMLButtonElement | undefined {
  return Array.from(page.querySelectorAll('button')).find(
    (b) => b.textContent?.trim() === name,
  );
}

describe('reading by organization', () => {
  it('is turned on by an administrator on the access page', async () => {
    const api = setUp(['admin']);
    const fixture = TestBed.createComponent(AccessPage);
    await settled(fixture);
    const page = fixture.nativeElement as HTMLElement;
    expect(text(page)).toContain('Reading by organization');
    expect(text(page)).toContain('Off: everyone sees every item.');
    button(page, 'Turn reading by organization on')!.click();
    await settled(fixture);
    expect(api.readSwitched).toEqual([true]);
    expect(text(page)).toContain(
      'On: people see only the items of the organizations they have access to',
    );
    expect(button(page, 'Turn reading by organization off')).toBeDefined();
  });

  it('cannot be turned on while the check of changes is off', async () => {
    const api = new ReadScopeApi();
    api.writeState = { checked: false };
    setUp(['admin'], api);
    const fixture = TestBed.createComponent(AccessPage);
    await settled(fixture);
    const page = fixture.nativeElement as HTMLElement;
    expect(button(page, 'Turn reading by organization on')?.disabled).toBe(
      true,
    );
  });

  it('shows no switch to other roles', async () => {
    setUp(['product-owner']);
    const fixture = TestBed.createComponent(AccessPage);
    await settled(fixture);
    const page = fixture.nativeElement as HTMLElement;
    expect(text(page)).toContain('Reading by organization');
    expect(button(page, 'Turn reading by organization on')).toBeUndefined();
  });

  it('is named in the history of access', () => {
    const change: AccessChange = {
      at: '2026-12-09T10:00:00Z',
      kind: 'read_switch',
      grantee: null,
      organization: null,
      old_level: null,
      new_level: null,
      checked: true,
      actor: 'ada',
      actor_subject: 's-1',
      reason: null,
    };
    expect(accessChangeText(change)).toBe('Reading by organization turned on');
    expect(accessChangeText({ ...change, checked: false })).toBe(
      'Reading by organization turned off',
    );
  });
});
