import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter, Router, withComponentInputBinding } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { Me, Run, RunChangeSets, RunItem, RunItemPage, RunPage, Source } from './api';
import { ApiError, ApiService, Change } from './api.service';
import { routes } from './app.routes';
import { Auth, WRITER_ROLES } from './auth';
import { ReconApi, RunItemFilter, RunQuery } from './recon-api';
import { SyncRun, SyncRuns, resultText } from './sync-runs';
import { settled } from './testing';

function source(extra: Partial<Source> = {}): Source {
  return {
    id: 2,
    code: 'vc',
    label: 'vCenter DC1',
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
    silent_since: null,
    config: null,
    ...extra,
  };
}

function run(id: number, extra: Partial<Run> = {}): Run {
  return {
    id,
    uid: '019b0000-0000-7000-8000-000000000001',
    source: 'vc',
    source_label: 'vCenter DC1',
    state: 'done',
    full: true,
    record_types: ['host'],
    mode: 'auto',
    expected: { host: 3 },
    received: { host: 3 },
    counts: { records: 3, create: 2, error: 1, created: 2, failed: 1 },
    message: null,
    started_by: 'service-account-vc',
    started_at: '2026-12-09T10:00:00Z',
    loaded_at: '2026-12-09T10:01:00Z',
    ended_at: '2026-12-09T10:02:00Z',
    ...extra,
  };
}

function item(key: string, extra: Partial<RunItem> = {}): RunItem {
  return {
    record_id: key.length,
    record_type: 'host',
    key,
    action: 'create',
    status: 'new',
    class_code: 'server',
    name: key,
    organization: null,
    item: { id: `ci-${key}`, name: `srv-${key}`, class_code: 'server', class_label: 'Server', deleted: false },
    matched_by: null,
    candidates: [],
    changes: null,
    messages: [],
    note: null,
    result: 'created',
    ...extra,
  };
}

class FakeRecon {
  sourceList: Source[] = [source(), source({ code: 'ldap', label: 'Directory', silent_since: '2026-12-01T03:45:00Z' })];
  runList: Run[] = [run(7), run(8, { state: 'planned', stop_reason: 'the first run of a source waits', counts: { records: 2, create: 2 } })];
  one: Run | null = run(7);
  queries: RunQuery[] = [];
  itemQueries: RunItemFilter[] = [];
  calls: unknown[][] = [];
  failure: ApiError | null = null;

  sources(): Promise<Source[]> {
    return Promise.resolve(this.sourceList);
  }
  source(code: string): Promise<Source> {
    return Promise.resolve(this.sourceList.find((s) => s.code === code) ?? source());
  }
  runs(query: RunQuery): Promise<RunPage> {
    this.queries.push(query);
    return Promise.resolve({ items: this.runList, limit: 50, offset: 0, more: false });
  }
  run(): Promise<Run | null> {
    return Promise.resolve(this.one);
  }
  runItems(_id: number, _limit: number, _offset: number, filter: RunItemFilter): Promise<RunItemPage> {
    this.itemQueries.push(filter);
    const all = [item('SN-1'), item('SN-3', { action: 'error', result: null, item: null, messages: ['unknown class "kiosk"'] })];
    const items = filter.errors ? all.filter((i) => i.messages.length > 0) : all;
    return Promise.resolve({ run_id: 7, items, limit: 100, offset: 0, more: false });
  }
  runChangeSets(): Promise<RunChangeSets> {
    return Promise.resolve({
      run_id: 7,
      change_sets: [
        {
          id: 41,
          batch: 1,
          kind: 'write',
          at: '2026-12-09T10:02:00Z',
          actor: 'source:vc',
          origin: 'sync',
          reason: null,
          ticket: null,
          items: 22,
          first_items: [item('SN-1').item!],
        },
      ],
    });
  }
  approveRun(id: number, change: Change): Promise<Run> {
    this.calls.push(['approve', id, change]);
    return this.failure ? Promise.reject(this.failure) : Promise.resolve(run(id, { state: 'loaded' }));
  }
  cancelRun(id: number, change: Change): Promise<Run> {
    this.calls.push(['cancel', id, change]);
    return Promise.resolve(run(id, { state: 'cancelled' }));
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

async function open(recon: FakeRecon, url: string, roles: string[] | null = null) {
  localStorage.clear();
  localStorage.setItem('cairn.author', 'Ana');
  TestBed.configureTestingModule({
    providers: [
      provideRouter(routes, withComponentInputBinding()),
      { provide: ApiService, useValue: {} as ApiService },
      { provide: ReconApi, useValue: recon },
      { provide: Auth, useValue: fakeAuth(roles) },
    ],
  });
  const harness = await RouterTestingHarness.create();
  if (url.startsWith('/sync-runs/')) {
    await harness.navigateByUrl(url, SyncRun);
  } else {
    await harness.navigateByUrl(url, SyncRuns);
  }
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

function button(el: HTMLElement, label: string): HTMLButtonElement | null {
  return el.querySelector(`button[aria-label="${label}"]`);
}

describe('Sync runs', () => {
  it('lists the runs with their state and result, and the sources with no recent successful run', async () => {
    const { el } = await open(new FakeRecon(), '/sync-runs');
    expect(el.querySelector('h1')?.textContent).toBe('Sync runs');
    const table = el.querySelector('#sync-runs')?.textContent ?? '';
    expect(table).toContain('2 created, 1 with an error');
    expect(table).toContain('Waiting for approval');
    expect(table).toContain('the first run of a source waits');
    expect(table).toContain('2 records: 2 to create');
    expect(el.querySelector('a[aria-label="Run 7"]')?.getAttribute('href')).toBe('/sync-runs/7');
    const silent = el.querySelector('#silent-sources')?.textContent ?? '';
    expect(silent).toContain('Directory');
    expect(silent).toContain('no successful run since 2026-12-01 03:45 UTC');
    expect(silent).not.toContain('vCenter DC1');
  });

  it('filters by source and state through the address', async () => {
    const recon = new FakeRecon();
    const { harness } = await open(recon, '/sync-runs?source=vc&state=planned');
    expect(recon.queries.at(-1)).toEqual({ source: 'vc', state: 'planned', limit: 50, offset: 0 });
    const el = harness.routeNativeElement as HTMLElement;
    (el.querySelector('select[name="state"]') as HTMLSelectElement).value = 'failed';
    (el.querySelector('form') as HTMLFormElement).dispatchEvent(new Event('submit'));
    await settled(harness.fixture);
    expect(TestBed.inject(Router).url).toBe('/sync-runs?source=vc&state=failed');
    expect(recon.queries.at(-1)).toEqual({ source: 'vc', state: 'failed', limit: 50, offset: 0 });
  });

  it('opens one run: its records with their messages, the errors alone, and its change sets', async () => {
    const recon = new FakeRecon();
    const { el, harness } = await open(recon, '/sync-runs/7');
    expect(el.querySelector('h1')?.textContent).toBe('Run 7 of vCenter DC1');
    expect(el.querySelector('dl.facts')?.textContent).toContain('2 created, 1 with an error');
    const records = el.querySelector('#run-items')?.textContent ?? '';
    expect(records).toContain('SN-1');
    expect(records).toContain('unknown class "kiosk"');
    const show = el.querySelector('select[name="show"]') as HTMLSelectElement;
    show.value = 'errors';
    show.dispatchEvent(new Event('change'));
    await settled(harness.fixture);
    expect(recon.itemQueries.at(-1)).toEqual({ errors: true });
    expect(el.querySelector('#run-items')?.textContent).not.toContain('SN-1');
    const sets = el.querySelector('#run-change-sets');
    expect(sets?.textContent).toContain('Items');
    expect(sets?.textContent).toContain('and 21 more');
    // An item reached from a sync run opens on its Sources tab (UX plan 5.3).
    expect(sets?.querySelector('a')?.getAttribute('href')).toBe('/cis/ci-SN-1?tab=sources');
    for (const link of Array.from(el.querySelectorAll('#run-items a[href^="/cis/"]'))) {
      expect(link.getAttribute('href')).toMatch(/\?tab=sources$/);
    }
  });

  it('lets a manager approve a run that waits, and offers no approval of a first run to an importer', async () => {
    const recon = new FakeRecon();
    recon.one = run(8, { state: 'planned', stop_reason: 'the first run of a source waits' });
    const { el, harness } = await open(recon, '/sync-runs/8', ['admin']);
    expect(el.querySelector('dl.facts')?.textContent).toContain('the first run of a source waits');
    button(el, 'Approve run 8')?.click();
    await settled(harness.fixture);
    expect(recon.calls).toEqual([['approve', 8, { actor: '' }]]);
    expect(el.querySelector('[role="status"]')?.textContent).toContain('Run 8 is approved');
    TestBed.resetTestingModule();

    const first = new FakeRecon();
    first.sourceList = [source({ first_run_approved: false })];
    first.one = run(8, { state: 'planned' });
    const importer = await open(first, '/sync-runs/8', ['importer']);
    expect(button(importer.el, 'Approve run 8')).toBeNull();
    expect(button(importer.el, 'Cancel run 8')).not.toBeNull();
    TestBed.resetTestingModule();

    const reader = await open(first, '/sync-runs/8', ['product-owner']);
    expect(button(reader.el, 'Cancel run 8')).toBeNull();
  });

  it('sends the run of a file to its import page, and says when a run cannot be read', async () => {
    const recon = new FakeRecon();
    recon.one = run(9, { state: 'planned', file: true });
    const { el } = await open(recon, '/sync-runs/9');
    expect(button(el, 'Approve run 9')).toBeNull();
    const link = Array.from(el.querySelectorAll('a')).find((a) => a.textContent?.includes('Open the import of this file'));
    expect(link?.getAttribute('href')).toBe('/import/file?run=9');
    TestBed.resetTestingModule();
    recon.one = null;
    const missing = await open(recon, '/sync-runs/10');
    expect(missing.el.querySelector('[role="alert"]')?.textContent).toContain('not found, or you may not read it');
  });

  it('words the result of a run', () => {
    expect(resultText({ created: 2, updated: 0, failed: 1, kept: 4 })).toBe('2 created, 1 with an error');
    expect(resultText({ records: 3, create: 3 })).toBe('');
    expect(resultText(null)).toBe('');
  });
});
