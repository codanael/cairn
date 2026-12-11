import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { MyOrganizations, SavedQuery, SavedQueryIn, SavedQueryList, SavedQueryPage, SavedQueryPatch, SearchQuery } from './api';
import { ApiError, Change } from './api.service';
import { Auth } from './auth';
import { SavedExportOptions, SavedQueriesApi, sharedWith } from './saved-queries-api';
import { cellText, columnLabel } from './saved-searches';
import { ExportedFile } from './search-api';
import { toAddress } from './search-query';
import { FakeApi, providers, settled } from './testing';

function saved(code: string, more: Partial<SavedQuery> = {}): SavedQuery {
  return {
    code,
    name: code.replaceAll('-', ' '),
    description: null,
    query: { v: 1, class: 'server' },
    class: 'server',
    owner_name: 'ada',
    mine: true,
    may_change: true,
    visibility: 'private',
    organization: null,
    favourite: false,
    needs_fix: false,
    problem: null,
    row_version: 1,
    created_at: '2026-12-11T10:00:00Z',
    updated_at: '2026-12-11T10:00:00Z',
    updated_by: 'ada',
    ...more,
  };
}

class FakeSaved implements Partial<SavedQueriesApi> {
  items: SavedQuery[] = [];
  calls: unknown[][] = [];
  runAnswer: SavedQueryPage | ApiError = {
    code: 'linux',
    name: 'Linux',
    total: 1,
    limit: 50,
    offset: 0,
    columns: ['name', 'attr:os_family'],
    items: [{ id: 'c-1', cells: { name: 'srv-01', 'attr:os_family': 'linux' } }],
  };
  writeError: ApiError | null = null;

  list(favourites = false): Promise<SavedQueryList> {
    this.calls.push(['list', favourites]);
    const items = favourites ? this.items.filter((q) => q.favourite) : this.items;
    return Promise.resolve({ total: items.length, limit: 200, offset: 0, items });
  }
  get(code: string): Promise<SavedQuery> {
    const found = this.items.find((q) => q.code === code);
    return found ? Promise.resolve(found) : Promise.reject(new ApiError(404, 'saved search not found'));
  }
  run(code: string, limit: number, offset: number): Promise<SavedQueryPage> {
    this.calls.push(['run', code, limit, offset]);
    return this.runAnswer instanceof ApiError ? Promise.reject(this.runAnswer) : Promise.resolve(this.runAnswer);
  }
  save(body: SavedQueryIn, change: Change): Promise<SavedQuery> {
    this.calls.push(['save', body, change]);
    if (this.writeError) {
      return Promise.reject(this.writeError);
    }
    return Promise.resolve(saved('copy-of-x', { name: body.name }));
  }
  update(code: string, body: SavedQueryPatch): Promise<SavedQuery> {
    this.calls.push(['update', code, body]);
    if (this.writeError) {
      return Promise.reject(this.writeError);
    }
    return Promise.resolve(saved(code, { name: body.name ?? code, visibility: body.visibility ?? 'private' }));
  }
  remove(code: string): Promise<void> {
    this.calls.push(['remove', code]);
    return Promise.resolve();
  }
  star(code: string, on: boolean): Promise<boolean> {
    this.calls.push(['star', code, on]);
    return Promise.resolve(on);
  }
  exportFile(code: string, options: SavedExportOptions): Promise<ExportedFile> {
    this.calls.push(['export', code, options]);
    return Promise.resolve({ blob: new Blob(['x']), name: `cairn-${code}-2026-12-11.csv` });
  }
}

class Api extends FakeApi {
  mine: MyOrganizations = {
    all: false,
    checked: true,
    default_organization_id: null,
    organizations: [
      { id: 'o-retail', name: 'Retail', level: 'write', granted: true, shared_read: false },
      { id: 'o-health', name: 'Health', level: 'read', granted: true, shared_read: false },
    ],
  };
  myOrganizations(): Promise<MyOrganizations> {
    return Promise.resolve(this.mine);
  }
  organizationTree() {
    return Promise.resolve([]);
  }
}

async function open(url: string, fake: FakeSaved, api = new Api()) {
  TestBed.configureTestingModule({ providers: [...providers(api), { provide: SavedQueriesApi, useValue: fake }] });
  const harness = await RouterTestingHarness.create(url);
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

function button(el: HTMLElement, text: string): HTMLButtonElement {
  const found = [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === text);
  if (!found) {
    throw new Error(`no button ${text}`);
  }
  return found;
}

describe('saved searches', () => {
  afterEach(() => vi.restoreAllMocks());

  it('lists the searches with their class, owner, sharing, star and the ones that need a fix', async () => {
    const fake = new FakeSaved();
    fake.items = [
      saved('linux', { name: 'Linux servers' }),
      saved('apps', { name: 'Shared apps', class: 'application', mine: false, owner_name: 'zoe', visibility: 'organization', organization: { id: 'o', name: 'Retail' }, favourite: true }),
      saved('broken', { name: 'Broken', class: null, needs_fix: true, problem: 'where: no attribute x' }),
    ];
    const { el, harness } = await open('/saved-searches', fake);
    const rows = [...el.querySelectorAll('tbody tr')].map((r) => r.textContent?.replace(/\s+/g, ' ').trim());
    expect(rows[0]).toContain('Linux servers');
    expect(rows[0]).toContain('Server');
    expect(rows[0]).toContain('You');
    expect(rows[0]).toContain('Only the owner');
    expect(rows[1]).toContain('zoe');
    expect(rows[1]).toContain('Retail');
    expect(rows[1]).toContain('Starred');
    expect(rows[2]).toContain('Needs a fix');
    expect(rows[2]).toContain('All classes');
    const star = button(el, 'Star');
    expect(star.getAttribute('aria-pressed')).toBe('false');
    star.click();
    await settled(harness.fixture);
    expect(fake.calls).toContainEqual(['star', 'linux', true]);
    expect(el.querySelectorAll('tbody tr')[0].textContent).toContain('Starred');
  });

  it('opens a search: its items as the user reads them, the export and its address, edit the filter', async () => {
    const fake = new FakeSaved();
    fake.items = [saved('linux', { name: 'Linux' })];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);
    URL.createObjectURL = vi.fn(() => 'blob:cairn/1');
    URL.revokeObjectURL = vi.fn();
    const { el, harness } = await open('/saved-searches/linux', fake);
    expect(el.querySelector('h1')?.textContent).toBe('Linux');
    expect(fake.calls).toContainEqual(['run', 'linux', 50, 0]);
    expect(el.querySelector('thead')?.textContent).toContain('Os family');
    expect(el.querySelector('tbody')?.textContent).toContain('srv-01');
    expect(el.textContent).toContain('/saved-queries/linux/export?format=csv');
    const edit = [...el.querySelectorAll('a')].find((a) => a.textContent === 'Edit the filter') as HTMLAnchorElement;
    expect(decodeURIComponent(edit.href)).toContain(`query=${toAddress({ v: 1, class: 'server' } as SearchQuery)}`);
    // The owner gets the filter back with the code, to save it into the same search.
    expect(edit.href).toContain('saved=linux');
    button(el, 'Download').click();
    await settled(harness.fixture);
    expect(fake.calls).toContainEqual(['export', 'linux', { format: 'csv' }]);
    expect(el.textContent).toContain('Downloaded cairn-linux-2026-12-11.csv.');
  });

  it('says what needs a fix, in words, when the search no longer runs', async () => {
    const fake = new FakeSaved();
    fake.items = [saved('broken', { needs_fix: true, problem: 'where: the class server has no attribute rack_slot' })];
    fake.runAnswer = new ApiError(422, 'this saved search needs a fix: where: the class server has no attribute rack_slot');
    const { el } = await open('/saved-searches/broken', fake);
    const alerts = [...el.querySelectorAll('[role="alert"]')].map((a) => a.textContent ?? '');
    expect(alerts.some((a) => a.includes('This search needs a fix: where: the class server has no attribute rack_slot'))).toBe(true);
    expect(alerts.some((a) => a.startsWith('This saved search needs a fix'))).toBe(true);
  });

  it('lets the owner change who sees it, and shows a refusal of the server', async () => {
    const fake = new FakeSaved();
    fake.items = [saved('linux', { name: 'Linux' })];
    const { el, harness } = await open('/saved-searches/linux', fake);
    button(el, 'Change the name or who sees it').click();
    await settled(harness.fixture);
    const org = el.querySelector('input[name="q-edit-who"][value="organization"]') as HTMLInputElement;
    expect(org).not.toBeNull();
    // Only the organizations the user may write are offered; "Everyone" is for administrators (open mode here).
    org.click();
    await settled(harness.fixture);
    const options = [...el.querySelectorAll('select[aria-label="Organization"] option')].map((o) => o.textContent);
    expect(options).toEqual(['Retail']);
    fake.writeError = new ApiError(403, 'to share a search with an organization, you need a role that may write');
    button(el, 'Save').click();
    await settled(harness.fixture);
    expect(fake.calls).toContainEqual(['update', 'linux', { name: 'Linux', description: null, visibility: 'organization', organization_id: 'o-retail', row_version: 1 }]);
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('To share a search with an organization');
  });

  it('offers a copy of a search of someone else, and no settings', async () => {
    localStorage.clear(); // another spec may leave an author name behind
    const fake = new FakeSaved();
    fake.items = [saved('theirs', { name: 'Theirs', mine: false, may_change: false, owner_name: 'zoe', visibility: 'everyone' })];
    const { el, harness } = await open('/saved-searches/theirs', fake);
    expect(el.textContent).not.toContain('Delete this search');
    expect(el.textContent).toContain('Everyone');
    const edit = [...el.querySelectorAll('a')].find((x) => x.textContent === 'Edit the filter') as HTMLAnchorElement;
    expect(edit.href).not.toContain('saved=');
    button(el, 'Save a copy').click();
    await settled(harness.fixture);
    expect(fake.calls).toContainEqual(['save', { name: 'Copy of Theirs', description: null, query: { v: 1, class: 'server' }, visibility: 'private' }, { actor: '' }]);
  });

  it('deletes a search after a confirmation', async () => {
    const fake = new FakeSaved();
    fake.items = [saved('linux', { name: 'Linux' })];
    const { el, harness } = await open('/saved-searches/linux', fake);
    button(el, 'Delete this search').click();
    await settled(harness.fixture);
    button(el, 'Delete').click();
    await settled(harness.fixture);
    expect(fake.calls).toContainEqual(['remove', 'linux']);
  });

  it('shows "Not found" for a search the user may not open', async () => {
    const { el } = await open('/saved-searches/nope', new FakeSaved());
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('The saved search was not found.');
  });

  it('writes cells and column names as people read them', () => {
    expect(columnLabel('name')).toBe('Name');
    expect(columnLabel('attr:os_family')).toBe('Os family');
    expect(columnLabel('identifier:serial')).toBe('Serial');
    expect(cellText('organization', { id: 'o', name: 'Retail' })).toBe('Retail');
    expect(cellText('x', ['a', 'b'])).toBe('a, b');
    expect(cellText('x', true)).toBe('Yes');
    expect(cellText('eol_status', 'ended')).not.toBe('ended');
    expect(sharedWith({ visibility: 'organization', organization: null })).toBe('An organization');
  });

  it('offers no sharing with an organization to a read-only role', async () => {
    const fake = new FakeSaved();
    fake.items = [saved('linux', { name: 'Linux' })];
    TestBed.configureTestingModule({ providers: [...providers(new Api()), { provide: SavedQueriesApi, useValue: fake }] });
    const auth = TestBed.inject(Auth);
    auth.mode.set('oidc');
    auth.user.set({ auth_mode: 'oidc', subject: 's', preferred_username: 'rita', name: 'Rita', roles: ['rssi'] });
    const harness = await RouterTestingHarness.create('/saved-searches/linux');
    await settled(harness.fixture);
    const el = harness.routeNativeElement as HTMLElement;
    button(el, 'Change the name or who sees it').click();
    await settled(harness.fixture);
    expect(el.querySelector('input[name="q-edit-who"][value="private"]')).not.toBeNull();
    expect(el.querySelector('input[name="q-edit-who"][value="organization"]')).toBeNull();
    expect(el.querySelector('input[name="q-edit-who"][value="everyone"]')).toBeNull();
  });
});
