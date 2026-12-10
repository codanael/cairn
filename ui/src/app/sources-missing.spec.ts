import { Type, computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter, withComponentInputBinding } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { Me, OrganizationNode, Run, RunPage, Source, SourceIn, SourcePatch } from './api';
import { ApiError, ApiService, Change } from './api.service';
import { routes } from './app.routes';
import { Auth, WRITER_ROLES } from './auth';
import { ReconApi, RunQuery } from './recon-api';
import { SourceDetail, SourceForm, Sources, planText, stopText, wholeNumber } from './sources';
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
    first_run_approved: true,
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
    state: 'planned',
    full: true,
    record_types: ['host'],
    mode: 'auto',
    expected: { host: 9 },
    received: { host: 9 },
    counts: { records: 9, create: 0, update: 1, unchanged: 8, missing: 1, retire: 1 },
    message: null,
    started_by: 'service-account-vc',
    started_at: '2026-12-09T10:00:00Z',
    loaded_at: '2026-12-09T10:01:00Z',
    ended_at: null,
    stop_reason: '1 of 10 records are missing, more than 10%',
    ...extra,
  };
}

const TREE: OrganizationNode[] = [{ id: 'org-it', name: 'IT', parent_id: null, depth: 0, active: true, children: 0, teams: 0, people: 0 }];

class FakeRecon {
  list: Source[] = [source('vc', { last_run: { id: 7, state: 'planned', started_at: '2026-12-09T10:00:00Z', ended_at: null } })];
  one: Source = source('vc');
  runList: Run[] = [run(7)];
  queries: RunQuery[] = [];
  calls: unknown[][] = [];
  failure: ApiError | null = null;
  listCalls = 0;

  sources(): Promise<Source[]> {
    this.listCalls++;
    return Promise.resolve(this.list);
  }
  source(): Promise<Source> {
    return Promise.resolve(this.one);
  }
  runs(query: RunQuery): Promise<RunPage> {
    this.queries.push(query);
    return Promise.resolve({ items: this.runList, limit: 20, offset: 0, more: false });
  }
  sourceHistory(): Promise<[]> {
    return Promise.resolve([]);
  }
  approveRun(id: number, change: Change): Promise<Run> {
    this.calls.push(['approve', id, change]);
    return this.failure ? Promise.reject(this.failure) : Promise.resolve(run(id, { state: 'loaded' }));
  }
  cancelRun(id: number, change: Change): Promise<Run> {
    this.calls.push(['cancel', id, change]);
    return this.failure ? Promise.reject(this.failure) : Promise.resolve(run(id, { state: 'cancelled' }));
  }
  createSource(body: SourceIn, change: Change): Promise<Source> {
    this.calls.push(['create', body, change]);
    return Promise.resolve(source(body.code));
  }
  updateSource(code: string, body: SourcePatch, change: Change): Promise<Source> {
    this.calls.push(['update', code, body, change]);
    return Promise.resolve(source(code));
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
  const field = el.querySelector(selector) as HTMLInputElement | HTMLSelectElement;
  field.value = value;
  field.dispatchEvent(new Event(field instanceof HTMLSelectElement ? 'change' : 'input'));
}

function button(el: HTMLElement, label: string): HTMLButtonElement | null {
  return el.querySelector(`button[aria-label="${label}"]`);
}

describe('Sources page: a run that waits for approval', () => {
  it('reads the plan only when asked, and approves the run there', async () => {
    const recon = new FakeRecon();
    const { el, harness } = await open(recon, '/sources', Sources);
    expect(el.querySelector('tbody tr')?.textContent).toContain('Waiting for approval');
    expect(recon.queries).toEqual([]);
    button(el, 'Show the plan of the run of VC')?.click();
    await settled(harness.fixture);
    expect(recon.queries).toEqual([{ source: 'vc', state: 'planned', limit: 1 }]);
    const row = el.querySelector('tbody tr') as HTMLElement;
    expect(row.textContent).toContain('Run 7: 9 records: 1 to update, 8 unchanged, 1 missing, 1 to retire');
    expect(row.textContent).toContain('Why it waits: 1 of 10 records are missing, more than 10%');
    button(el, 'Approve run 7')?.click();
    await settled(harness.fixture);
    expect(recon.calls).toEqual([['approve', 7, { actor: 'Ana' }]]);
    expect(el.querySelector('[role="status"]')?.textContent).toContain('Run 7 is approved');
    expect(recon.listCalls).toBe(2);
  });

  it('cancels after a second click, and shows no approval of a first run to an importer', async () => {
    const recon = new FakeRecon();
    recon.list = [source('vc', { first_run_approved: false, last_run: { id: 7, state: 'planned', started_at: '2026-12-09T10:00:00Z', ended_at: null } })];
    const { el, harness } = await open(recon, '/sources', Sources, ['importer']);
    button(el, 'Show the plan of the run of VC')?.click();
    await settled(harness.fixture);
    expect(button(el, 'Approve run 7')).toBeNull();
    button(el, 'Cancel run 7')?.click();
    await settled(harness.fixture);
    expect(recon.calls).toEqual([]);
    const sure = Array.from(el.querySelectorAll('button')).find((b) => b.textContent?.trim() === 'Cancel the run') as HTMLButtonElement;
    sure.click();
    await settled(harness.fixture);
    expect(recon.calls).toEqual([['cancel', 7, { actor: '' }]]);
  });

  it('shows the plan to a reader without actions, and says when the run no longer waits or is refused', async () => {
    const recon = new FakeRecon();
    const reader = await open(recon, '/sources', Sources, ['product-owner']);
    button(reader.el, 'Show the plan of the run of VC')?.click();
    await settled(reader.harness.fixture);
    expect(reader.el.textContent).toContain('Run 7: 9 records');
    expect(button(reader.el, 'Approve run 7')).toBeNull();
    expect(button(reader.el, 'Cancel run 7')).toBeNull();
    TestBed.resetTestingModule();

    recon.runList = [];
    const gone = await open(recon, '/sources', Sources);
    button(gone.el, 'Show the plan of the run of VC')?.click();
    await settled(gone.harness.fixture);
    expect(gone.el.querySelector('[role="alert"]')?.textContent).toContain('no longer waits for approval');
    TestBed.resetTestingModule();

    recon.runList = [run(7)];
    recon.failure = new ApiError(403, 'you have no write access to the organization of this source');
    const { el, harness } = await open(recon, '/sources', Sources, ['importer']);
    button(el, 'Show the plan of the run of VC')?.click();
    await settled(harness.fixture);
    button(el, 'Approve run 7')?.click();
    await settled(harness.fixture);
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('You may not change run 7: you have no write access');
  });

  it('says when a source has had no successful run for a while', async () => {
    const recon = new FakeRecon();
    recon.list = [source('vc', { silent_since: '2026-12-01T08:00:00Z' })];
    const { el } = await open(recon, '/sources', Sources);
    expect(el.querySelector('tbody tr')?.textContent).toContain('No successful run since 2026-12-01 08:00');
  });
});

describe('Source page: missing records and the safety stop', () => {
  it('shows the settings, and the plan of a run that waits', async () => {
    const recon = new FakeRecon();
    recon.one = source('vc', { on_missing: 'retire', stale_after_hours: 48, stop_create_pct: 5 });
    const { el } = await open(recon, '/sources/vc', SourceDetail);
    const facts = el.querySelector('dl.facts')?.textContent ?? '';
    expect(facts).toContain('Retire the item, after 2 full runs');
    expect(facts).toContain('48 hours: counts as missing');
    expect(facts).toContain('more than 10% missing');
    expect(facts).toContain('more than 5% to create');
    const runs = el.querySelector('#runs')?.textContent ?? '';
    expect(runs).toContain('Waiting for approval');
    expect(runs).toContain('Plan: 9 records: 1 to update, 8 unchanged, 1 missing, 1 to retire');
  });
});

describe('Source form: missing records and the safety stop', () => {
  it('sends the policy and the limits of a new source, and checks them first', async () => {
    const recon = new FakeRecon();
    const { el, harness } = await open(recon, '/sources/new', SourceForm);
    input(el, '#s-code', 'vc');
    input(el, '#s-label', 'VC');
    input(el, '#s-org', 'org-it');
    input(el, '#s-grace', '0');
    input(el, '#s-stop-create', '150');
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(el.querySelector('#e-s-grace')?.textContent).toContain('1 to 100');
    expect(el.querySelector('#e-s-stop-create')?.textContent).toContain('0 to 100');
    expect(el.querySelector('#s-grace')?.getAttribute('aria-invalid')).toBe('true');
    expect(recon.calls).toEqual([]);

    input(el, '#s-missing', 'retire');
    input(el, '#s-grace', '3');
    input(el, '#s-stale', '72');
    input(el, '#s-stop-create', '20');
    input(el, '#s-stop-missing', '');
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    const [kind, body] = recon.calls[0] as [string, SourceIn];
    expect(kind).toBe('create');
    expect(body).toMatchObject({
      on_missing: 'retire',
      missing_grace_runs: 3,
      stale_after_hours: 72,
      stop_missing_pct: null,
      stop_create_pct: 20,
      stop_update_pct: null,
      stop_min_records_pct: 50,
    });
  });

  it('sends only the limits that changed; an empty limit turns it off', async () => {
    const recon = new FakeRecon();
    const { el, harness } = await open(recon, '/sources/vc/edit', SourceForm);
    expect((el.querySelector('#s-stop-missing') as HTMLInputElement).value).toBe('10');
    input(el, '#s-stop-missing', '');
    input(el, '#s-stop-update', '25');
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(recon.calls[0]).toEqual(['update', 'vc', { stop_missing_pct: null, stop_update_pct: 25, row_version: 3 }, { actor: 'Ana', reason: '', ticket: '' }]);
  });
});

describe('Sources helpers: plans and limits', () => {
  it('say a plan, the stop and a number in words', () => {
    expect(planText({ records: 1, create: 1 })).toBe('1 record: 1 to create');
    expect(planText({ records: 0 })).toBe('0 records');
    expect(planText({})).toBe('');
    expect(planText({ records: 3, delete: 2, review: 1 })).toBe('3 records: 1 to review, 2 to delete');
    expect(stopText({ stop_missing_pct: null, stop_update_pct: null, stop_create_pct: null, stop_min_records_pct: null })).toBe(
      'A run waits for approval: the first run; a run with no records.',
    );
    expect(wholeNumber(' 7 ', 0, 100)).toBe(7);
    expect(wholeNumber('', 0, 100)).toBeNull();
    expect(wholeNumber('1.5', 0, 100)).toBeNaN();
    expect(wholeNumber('101', 0, 100)).toBeNaN();
  });
});
