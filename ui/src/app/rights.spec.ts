import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { ClassRights, Me, Right, RightChange, RightsMatrix } from './api';
import { ApiError } from './api.service';
import { Auth, WRITER_ROLES } from './auth';
import { Rights } from './rights';
import { RightsPage, changeText, effectiveRight } from './rights-page';
import { FakeApi, ci, providers, settled } from './testing';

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


/** FakeApi with the rights endpoints. */
class RightsApi extends FakeApi {
  mine: ClassRights[] | ApiError = [
    { class: 'ci', actions: ['create', 'update', 'link', 'import'] },
    { class: 'server', actions: [] },
    { class: 'application', actions: ['create', 'update', 'delete', 'link'] },
  ];
  matrix: RightsMatrix = {
    version: 7,
    actions: [
      { code: 'create', label: 'Create' },
      { code: 'update', label: 'Change' },
      { code: 'delete', label: 'Delete' },
      { code: 'link', label: 'Link' },
      { code: 'import', label: 'Import' },
    ],
    roles: [
      { code: 'admin', label: 'Administrator', can_write: true },
      { code: 'product-owner', label: 'Product owner', can_write: true },
      { code: 'rssi', label: 'RSSI', can_write: false },
    ],
    classes: [
      { code: 'ci', label: 'Configuration item', parent: null, depth: 0, is_abstract: true },
      { code: 'host', label: 'Host', parent: 'ci', depth: 1, is_abstract: true },
      { code: 'server', label: 'Server', parent: 'host', depth: 2, is_abstract: false },
    ],
    rules: [
      { role: 'admin', class: 'ci', action: 'delete', allowed: true },
      { role: 'product-owner', class: 'ci', action: 'update', allowed: true },
    ],
    effective: [],
  };
  changes: RightChange[] = [
    {
      at: '2026-12-08T10:00:00Z',
      role: 'product-owner',
      class: 'host',
      action: 'update',
      old_allowed: null,
      new_allowed: false,
      actor: 'ada',
      actor_subject: 'sub-ada',
      reason: 'infrastructure team only',
    },
  ];
  saves: Right[][] = [];
  sentVersions: number[] = [];
  saveError: ApiError | null = null;

  myRights(): Promise<ClassRights[]> {
    return this.mine instanceof ApiError ? Promise.reject(this.mine) : Promise.resolve(this.mine);
  }
  rights(): Promise<RightsMatrix> {
    return Promise.resolve(this.matrix);
  }
  setRights(rules: Right[], version: number): Promise<RightsMatrix> {
    this.saves.push(rules);
    this.sentVersions.push(version);
    if (this.saveError) {
      return Promise.reject(this.saveError);
    }
    return Promise.resolve({ ...this.matrix, rules });
  }
  rightsHistory(): Promise<RightChange[]> {
    return Promise.resolve(this.changes);
  }
}

function setUp(roles: string[] | null, api = new RightsApi()) {
  TestBed.configureTestingModule({ providers: [...providers(api), { provide: Auth, useValue: fakeAuth(roles) }] });
  return api;
}

function text(el: Element | null): string {
  return (el?.textContent ?? '').replace(/\s+/g, ' ');
}

function links(el: Element, name: string): number {
  return Array.from(el.querySelectorAll('a')).filter((a) => a.textContent?.trim() === name).length;
}

function buttons(el: Element, name: string): number {
  return Array.from(el.querySelectorAll('button')).filter((b) => b.textContent?.trim() === name).length;
}

describe('rights of the signed-in user', () => {
  it('allows everything with sign-in off', () => {
    setUp(null);
    const rights = TestBed.inject(Rights);
    expect(rights.can('delete', 'server')).toBe(true);
    expect(rights.isAdmin()).toBe(true);
  });

  it('follows the rights per class once read', async () => {
    setUp(['product-owner']);
    const rights = TestBed.inject(Rights);
    TestBed.tick();
    expect(rights.can('update', 'application')).toBe(false); // still loading: nothing shown yet
    await Promise.resolve();
    await Promise.resolve();
    expect(rights.can('update', 'application')).toBe(true);
    expect(rights.can('delete', 'application')).toBe(true);
    expect(rights.can('update', 'server')).toBe(false);
    expect(rights.can('import')).toBe(true);
    expect(rights.can('delete', 'unknown')).toBe(false);
    expect(rights.isAdmin()).toBe(false);
  });

  it('falls back on the writer roles when the rights cannot be read', async () => {
    const api = new RightsApi();
    api.mine = new ApiError(503, 'down');
    setUp(['importer'], api);
    const rights = TestBed.inject(Rights);
    TestBed.tick();
    await new Promise((r) => setTimeout(r));
    expect(rights.can('update', 'server')).toBe(true);
  });
});

describe('write actions per class', () => {
  it('shows Edit and Delete on an application of a product owner, not on a server', async () => {
    const api = setUp(['product-owner']);
    api.ci = ci('1', 'demo-app-billing', 'application');
    const harness = await RouterTestingHarness.create('/cis/1');
    await settled(harness.fixture);
    const page = harness.routeNativeElement as HTMLElement;
    expect(page.querySelector('h1')?.textContent).toBe('demo-app-billing');
    expect(links(page, 'Edit')).toBe(1);
    expect(buttons(page, 'Delete')).toBe(1);

    api.ci = ci('2', 'demo-srv-1', 'server');
    await harness.navigateByUrl('/cis/2');
    await settled(harness.fixture);
    expect(page.querySelector('h1')?.textContent).toBe('demo-srv-1');
    expect(links(page, 'Edit')).toBe(0);
    expect(buttons(page, 'Delete')).toBe(0);
  });

  it('opens the edit form only for a class the user may change, else the item page', async () => {
    const api = setUp(['product-owner']);
    api.ci = ci('2', 'demo-srv-1', 'server');
    const harness = await RouterTestingHarness.create();
    await harness.navigateByUrl('/cis/2/edit');
    await settled(harness.fixture);
    const page = harness.routeNativeElement as HTMLElement;
    expect(TestBed.inject(Router).url).toBe('/cis/2');
    expect(page.querySelector('h1')?.textContent).toBe('demo-srv-1');

    api.ci = ci('1', 'demo-app-billing', 'application');
    await harness.navigateByUrl('/cis/1/edit');
    await settled(harness.fixture);
    expect(TestBed.inject(Router).url).toBe('/cis/1/edit');
  });

  it('shows the CSV import only to users who may import', async () => {
    const api = new RightsApi();
    api.mine = [{ class: 'application', actions: ['create', 'update'] }];
    setUp(['product-owner'], api);
    const harness = await RouterTestingHarness.create('/');
    await settled(harness.fixture);
    const page = harness.routeNativeElement as HTMLElement;
    expect(text(page)).toContain('New configuration item');
    expect(text(page)).not.toContain('Import from a CSV file');
  });

  it('offers only the classes the user may create', async () => {
    const api = new RightsApi();
    api.mine = [
      { class: 'application', actions: ['create'] },
      { class: 'server', actions: [] },
    ];
    setUp(['product-owner'], api);
    const harness = await RouterTestingHarness.create('/cis/new');
    await settled(harness.fixture);
    const options = Array.from((harness.routeNativeElement as HTMLElement).querySelectorAll('#f-class option')).map((o) => o.textContent?.trim());
    expect(options).toContain('Application');
    expect(options).not.toContain('Server');
  });
});

describe('the rights page', () => {
  it('lets an administrator change a right and save every right', async () => {
    const api = setUp(['admin']);
    const fixture = TestBed.createComponent(RightsPage);
    await settled(fixture);
    const page = fixture.nativeElement as HTMLElement;
    expect(page.querySelector('h1')?.textContent).toBe('Rights');
    expect(text(page)).toContain('RSSI: read everything, change nothing.');
    const headings = Array.from(page.querySelectorAll('h2')).map((h) => h.textContent?.trim());
    expect(headings).toContain('Administrator');
    expect(headings).toContain('Product owner');
    expect(headings).not.toContain('RSSI');

    // The classes are folded to the top level (UX plan step U17): Server shows once Host is open.
    expect(page.querySelector('select[aria-label="Product owner, Server, Change"]')).toBeNull();
    page.querySelector<HTMLButtonElement>('button[aria-label="Classes under Host, Product owner"]')!.click();
    await settled(fixture);
    const cell = page.querySelector<HTMLSelectElement>('select[aria-label="Product owner, Server, Change"]');
    expect(cell).not.toBeNull();
    expect(cell?.selectedOptions[0].textContent?.trim()).toBe('Inherited: yes'); // from the right on ci
    cell!.value = 'no';
    cell!.dispatchEvent(new Event('change'));
    page.querySelector<HTMLButtonElement>('button[type=submit]')?.click();
    await settled(fixture);
    expect(api.saves.length).toBe(1);
    expect(api.saves[0]).toContainEqual({ role: 'product-owner', class: 'server', action: 'update', allowed: false });
    expect(api.saves[0]).toContainEqual({ role: 'admin', class: 'ci', action: 'delete', allowed: true });
    expect(api.sentVersions).toEqual([7]); // the version read with the rights
    expect(text(page)).toContain('The rights are saved.');
  });

  it('marks a folded branch whose subclasses have rights of their own', async () => {
    const api = new RightsApi();
    api.matrix = { ...api.matrix, rules: [...api.matrix.rules, { role: 'product-owner', class: 'server', action: 'update', allowed: false }] };
    setUp(['admin'], api);
    const fixture = TestBed.createComponent(RightsPage);
    await settled(fixture);
    const page = fixture.nativeElement as HTMLElement;
    const marked = page.querySelector<HTMLButtonElement>('button[aria-label="Classes under Host, Product owner, 1 own right below"]');
    expect(marked).not.toBeNull();
    expect(text(marked)).toContain('1 own right below');
    // The other role has no right under Host: no mark.
    expect(page.querySelector('button[aria-label="Classes under Host, Administrator"]')).not.toBeNull();
    // Open, the rows show the rights themselves: the mark goes.
    marked!.click();
    await settled(fixture);
    const open = page.querySelector<HTMLButtonElement>('button[aria-label="Classes under Host, Product owner"]');
    expect(open?.getAttribute('aria-expanded')).toBe('true');
    expect(text(open)).not.toContain('own right');
  });

  it('says plainly when someone else changed the rights in the meantime', async () => {
    const api = new RightsApi();
    api.saveError = new ApiError(409, 'the rights were changed by someone else: read them again');
    setUp(['admin'], api);
    const fixture = TestBed.createComponent(RightsPage);
    await settled(fixture);
    const page = fixture.nativeElement as HTMLElement;
    page.querySelector<HTMLButtonElement>('button[type=submit]')?.click();
    await settled(fixture);
    expect(page.querySelector('[role=alert]')?.textContent).toContain('Someone else changed the rights since you opened this page.');
    expect(text(page)).not.toContain('The rights are saved.');
  });

  it('says why a save failed', async () => {
    const api = new RightsApi();
    api.saveError = new ApiError(403, 'only an administrator can change the rights');
    setUp(['admin'], api);
    const fixture = TestBed.createComponent(RightsPage);
    await settled(fixture);
    const page = fixture.nativeElement as HTMLElement;
    page.querySelector<HTMLButtonElement>('button[type=submit]')?.click();
    await settled(fixture);
    expect(page.querySelector('[role=alert]')?.textContent).toContain('only an administrator can change the rights');
  });

  it('shows the rights read-only to other roles, with the recent changes', async () => {
    setUp(['risk-manager']);
    const fixture = TestBed.createComponent(RightsPage);
    await settled(fixture);
    const page = fixture.nativeElement as HTMLElement;
    expect(page.querySelectorAll('select').length).toBe(0);
    expect(buttons(page, 'Save the rights')).toBe(0);
    expect(text(page)).toContain('Yes');
    expect(text(page)).toContain('infrastructure team only');
    expect(text(page)).toContain('Inherited → No');
  });

  it('works out inherited rights from the nearest class with its own right', () => {
    const parents = new Map<string, string | null>([
      ['ci', null],
      ['host', 'ci'],
      ['server', 'host'],
    ]);
    const draft = new Map([
      ['po|ci|update', true],
      ['po|host|update', false],
    ]);
    expect(effectiveRight(draft, parents, 'po', 'server', 'update')).toBe(false);
    expect(effectiveRight(draft, parents, 'po', 'ci', 'update')).toBe(true);
    expect(effectiveRight(draft, parents, 'po', 'server', 'delete')).toBe(false);
    expect(changeText({ ...new RightsApi().changes[0], old_allowed: true, new_allowed: null })).toBe('Yes → Inherited');
  });
});
