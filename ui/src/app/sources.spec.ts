import { Type, computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter, withComponentInputBinding } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { Me, OrganizationNode, Run, RunPage, Source, SourceChange, SourceIn, SourcePatch } from './api';
import { client } from './api/client.gen';
import { ApiError, ApiService, Change } from './api.service';
import { routes } from './app.routes';
import { Auth, WRITER_ROLES } from './auth';
import { ReconApi, RunQuery } from './recon-api';
import { SourceDetail, SourceForm, Sources, changeText, countsText, kindText } from './sources';
import { settled } from './testing';

function source(code: string, extra: Partial<Source> = {}): Source {
  return {
    id: 2,
    code,
    label: code.toUpperCase(),
    kind: 'push',
    connector: null,
    priority: 100,
    organization: { id: 'org-it', name: 'IT' },
    subject: 'sub-feeder',
    roles: ['importer'],
    enabled: true,
    on_missing: 'mark',
    missing_grace_runs: 2,
    stale_after_hours: null,
    stop_missing_pct: 10,
    stop_update_pct: null,
    stop_create_pct: null,
    stop_min_records_pct: 50,
    first_run_approved: false,
    row_version: 3,
    created_at: '2026-12-09T10:00:00Z',
    updated_at: '2026-12-09T10:00:00Z',
    last_run: null,
    config: null,
    ...extra,
  };
}

function run(id: number, extra: Partial<Run> = {}): Run {
  return {
    id,
    uid: '019b0000-0000-7000-8000-000000000001',
    source: 'vc',
    source_label: 'VC',
    state: 'loaded',
    full: true,
    record_types: ['vm'],
    mode: 'auto',
    expected: { vm: 2 },
    received: { vm: 2, host: 1 },
    counts: {},
    message: null,
    started_by: 'service-account-vc',
    started_at: '2026-12-09T10:00:00Z',
    loaded_at: '2026-12-09T10:01:00Z',
    ended_at: null,
    ...extra,
  };
}

const TREE: OrganizationNode[] = [
  { id: 'org-it', name: 'IT', parent_id: null, depth: 0, active: true, children: 1, teams: 0, people: 0 },
  { id: 'org-retail', name: 'Retail', parent_id: 'org-it', depth: 1, active: true, children: 0, teams: 0, people: 0 },
];

class FakeRecon {
  list: Source[] | ApiError = [source('vc', { last_run: { id: 4, state: 'failed', started_at: '2026-12-09T10:00:00Z', ended_at: null } })];
  one: Source = source('vc');
  runList: Run[] = [];
  changes: SourceChange[] = [];
  writes: unknown[][] = [];
  writeError: ApiError | null = null;
  queries: RunQuery[] = [];
  historyCalls = 0;

  sources(): Promise<Source[]> {
    return this.list instanceof ApiError ? Promise.reject(this.list) : Promise.resolve(this.list);
  }
  source(): Promise<Source> {
    return Promise.resolve(this.one);
  }
  runs(query: RunQuery): Promise<RunPage> {
    this.queries.push(query);
    return Promise.resolve({ items: this.runList, limit: 20, offset: 0, more: false });
  }
  sourceHistory(): Promise<SourceChange[]> {
    this.historyCalls++;
    return Promise.resolve(this.changes);
  }
  createSource(body: SourceIn, change: Change): Promise<Source> {
    this.writes.push(['create', body, change]);
    return this.writeError ? Promise.reject(this.writeError) : Promise.resolve(source(body.code));
  }
  updateSource(code: string, body: SourcePatch, change: Change): Promise<Source> {
    this.writes.push(['update', code, body, change]);
    return this.writeError ? Promise.reject(this.writeError) : Promise.resolve(source(code));
  }
}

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

async function open<T>(recon: FakeRecon, url: string, component: Type<T>, roles: string[] | null = null) {
  localStorage.clear();
  localStorage.setItem('cairn.author', 'Ana');
  const api = { organizationTree: () => Promise.resolve(TREE) } as unknown as ApiService;
  TestBed.configureTestingModule({
    providers: [
      provideRouter(routes, withComponentInputBinding()),
      { provide: ApiService, useValue: api },
      { provide: ReconApi, useValue: recon },
      { provide: Auth, useValue: fakeAuth(roles) },
    ],
  });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl(url, component);
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

function input(el: HTMLElement, selector: string, value: string): void {
  const field = el.querySelector(selector) as HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement;
  field.value = value;
  field.dispatchEvent(new Event(field instanceof HTMLSelectElement ? 'change' : 'input'));
}

describe('Sources page', () => {
  it('lists the sources with their kind, owner and last run; a failed run is marked', async () => {
    const { el } = await open(new FakeRecon(), '/sources', Sources);
    expect(el.querySelector('h1')?.textContent).toBe('Sources');
    const row = el.querySelector('tbody tr') as HTMLElement;
    expect(row.textContent).toContain('VC');
    expect(row.textContent).toContain('Sends its records');
    expect(row.textContent).toContain('IT');
    expect(row.querySelector('.field-error')?.textContent).toBe('Failed');
    expect(el.querySelector('a[href="/sources/new"]')?.textContent).toBe('Add a source');
  });

  it('offers no add link to a user who is not an administrator, and says when the list cannot be read', async () => {
    const recon = new FakeRecon();
    const { el } = await open(recon, '/sources', Sources, ['product-owner']);
    expect(el.querySelector('a[href="/sources/new"]')).toBeNull();
    TestBed.resetTestingModule();
    recon.list = new ApiError(null, '');
    const second = await open(recon, '/sources', Sources);
    expect(second.el.querySelector('[role="alert"]')?.textContent).toContain('the server cannot be reached');
  });

  it('shows a source with its runs, and its history to an administrator', async () => {
    const recon = new FakeRecon();
    recon.one = source('vc', { kind: 'connector', connector: 'vcenter', config: { settings: { url: 'https://vc' }, secret_name: 'vc-secret' } });
    recon.runList = [run(5, { state: 'failed', message: 'the counts do not match (vm: 3 sent, 2 arrived)', ended_at: '2026-12-09T10:02:00Z' }), run(4)];
    recon.changes = [
      { id: 2, at: '2026-12-09T11:00:00Z', kind: 'source', op: 'U', diff: { label: ['VC', 'vCenter'], enabled: [true, false] }, change_set: { actor: 'ada', reason: 'rename', ticket: null, origin: 'ui' } },
    ];
    const { el } = await open(recon, '/sources/vc', SourceDetail);
    expect(el.querySelector('h1')?.textContent).toBe('VC');
    expect(el.querySelector('dl.facts')?.textContent).toContain('Connector: vCenter');
    expect(el.querySelector('dl.facts')?.textContent).toContain('vc-secret');
    expect(recon.queries[0]).toEqual({ source: 'vc', limit: 20 });
    const runs = el.querySelector('#runs') as HTMLElement;
    expect(runs.textContent).toContain('vm: 3 sent, 2 arrived');
    expect(runs.textContent).toContain('host 1, vm 2');
    expect(runs.querySelector('.field-error')?.textContent).toBe('Failed');
    expect(el.querySelector('#source-history')?.textContent).toContain('Name: VC → vCenter');
    expect(el.querySelector('a[href="/sources/vc/edit"]')).not.toBeNull();
  });

  it('shows no history and no edit link to other users', async () => {
    const recon = new FakeRecon();
    const { el } = await open(recon, '/sources/vc', SourceDetail, ['importer']);
    expect(el.textContent).toContain('No runs.');
    expect(el.querySelector('#source-history')).toBeNull();
    expect(el.querySelector('a[href="/sources/vc/edit"]')).toBeNull();
    expect(recon.historyCalls).toBe(0);
  });

  it('adds a source after the fields are checked', async () => {
    const recon = new FakeRecon();
    const { el, harness } = await open(recon, '/sources/new', SourceForm);
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(el.querySelector('#e-s-code')?.textContent).toContain('lower case');
    expect(el.querySelector('#e-s-label')?.textContent).toBe('Give a name.');
    expect(el.querySelector('#e-s-org')).not.toBeNull();
    expect(recon.writes).toEqual([]);
    // A run never writes as an administrator: no such role is offered.
    const offered = [...el.querySelectorAll('fieldset label.check')].map((l) => l.textContent?.trim());
    expect(offered).toContain('importer');
    expect(offered).not.toContain('admin');

    input(el, '#s-code', 'vcenter-dc1');
    input(el, '#s-kind', 'connector');
    await settled(harness.fixture);
    input(el, '#s-label', 'vCenter DC1');
    input(el, '#s-org', 'org-retail');
    input(el, '#s-subject', 'sub-vc');
    input(el, '#s-secret', 'vc-secret');
    input(el, '#s-settings', '{"url": "https://vc1"}');
    input(el, '#s-reason', 'new source');
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    const [kind, body, change] = recon.writes[0] as [string, SourceIn, Change];
    expect(kind).toBe('create');
    expect(body).toMatchObject({
      code: 'vcenter-dc1',
      kind: 'connector',
      connector: 'vcenter',
      label: 'vCenter DC1',
      organization_id: 'org-retail',
      subject: 'sub-vc',
      roles: ['importer'],
      enabled: true,
      on_missing: 'mark',
      priority: null,
      config: { settings: { url: 'https://vc1' }, secret_name: 'vc-secret' },
    });
    expect(change).toEqual({ actor: 'Ana', reason: 'new source', ticket: '' });
  });

  it('refuses settings that are not a JSON object, and shows the refusal of the server', async () => {
    const recon = new FakeRecon();
    const { el, harness } = await open(recon, '/sources/new', SourceForm);
    input(el, '#s-code', 'ldap');
    input(el, '#s-kind', 'connector');
    await settled(harness.fixture);
    input(el, '#s-label', 'Directory');
    input(el, '#s-org', 'org-it');
    input(el, '#s-settings', '[1, 2]');
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(el.querySelector('#e-s-settings')?.textContent).toContain('JSON object');
    expect(recon.writes).toEqual([]);
    input(el, '#s-settings', '{"password": "x"}');
    recon.writeError = new ApiError(422, 'settings hold no password, token or secret: give the name of the secret instead');
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('settings hold no password');
  });

  it('changes only what was changed, with the version read', async () => {
    const recon = new FakeRecon();
    const { el, harness } = await open(recon, '/sources/vc/edit', SourceForm);
    expect(el.querySelector('#s-code')).toBeNull();
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(el.textContent).toContain('There are no changes to save.');
    expect(recon.writes).toEqual([]);
    input(el, '#s-label', 'vCenter');
    (el.querySelector('#s-enabled') as HTMLInputElement).click();
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(recon.writes[0]).toEqual(['update', 'vc', { label: 'vCenter', enabled: false, row_version: 3 }, { actor: 'Ana', reason: '', ticket: '' }]);
  });
});

describe('Sources helpers', () => {
  it('say the kind, the counts and a change in words', () => {
    expect(kindText({ kind: 'connector', connector: 'ldap' })).toBe('Connector: Directory (LDAP)');
    expect(kindText({ kind: 'manual', connector: null })).toBe('Edits by hand');
    expect(countsText({ vm: 2, host: 1 })).toBe('host 1, vm 2');
    expect(countsText(null)).toBe('—');
    const added: SourceChange = { id: 1, at: '', kind: 'config', op: 'I', diff: { secret_name: [null, 'vc'] }, change_set: null };
    expect(changeText(added)).toBe('Settings added. Secret name: vc');
  });
});

describe('ReconApi', () => {
  beforeEach(() => client.setConfig({ baseUrl: 'http://cairn.test' }));
  afterEach(() => {
    client.setConfig({ baseUrl: '' });
    vi.restoreAllMocks();
  });

  it('sends the run filters in the query string and the change headers with a write', async () => {
    const fetch = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(new Response(JSON.stringify({ items: [], limit: 20, offset: 0, more: false }), { status: 200, headers: { 'Content-Type': 'application/json' } }))
      .mockResolvedValueOnce(new Response(JSON.stringify(source('vc')), { status: 200, headers: { 'Content-Type': 'application/json' } }));
    const recon = new ReconApi();
    await recon.runs({ source: 'vc', limit: 20 });
    expect((fetch.mock.calls[0][0] as Request).url).toBe('http://cairn.test/sync-runs?source=vc&limit=20');
    await recon.updateSource('vc', { label: 'x', row_version: 3 }, { actor: 'Łukasz' });
    const request = fetch.mock.calls[1][0] as Request;
    expect(request.method).toBe('PATCH');
    expect(request.url).toBe('http://cairn.test/sources/vc');
    expect(request.headers.get('X-Actor')).toBe('%C5%81ukasz');
  });
});
