import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter, withComponentInputBinding } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { Feed, HomeTodo, Job, Me, Run, RunPage, Source } from './api';
import { ApiError, ApiService } from './api.service';
import { routes } from './app.routes';
import { Auth, WRITER_ROLES } from './auth';
import { FeedsApi } from './feeds-api';
import { HomeApi } from './home-api';
import { failedLastDay, failedText } from './home-platform';
import { needText, runSummary } from './run-text';
import { settled } from './testing';
import { Todo } from './todo';
import { boundedText, nothingToDo, qualityText, runsText, todoRows } from './todo-rows';

/** The accessible name of an element named by `aria-labelledby` (the ids in order, their text joined by a space). */
function labelledName(el: Element): string {
  const ids = (el.getAttribute('aria-labelledby') ?? '').split(/\s+/).filter((id) => id);
  return ids.map((id) => el.ownerDocument.getElementById(id)?.textContent?.trim() ?? '').join(' ');
}

// UX plan step U15: "To do" of Data care, its blocks on Home, "Platform" on the Home of an administrator, and the
// sentence of a run.

function todo(extra: Partial<HomeTodo> = {}): HomeTodo {
  return {
    runs: { waiting: 2, held: 1, failed: 1 },
    bound: 1000,
    to_review: 7,
    to_link: 12,
    duplicates: 4,
    quality: { day: '2026-12-16', errors: 131, rules: 6, worst: { code: 'app-owner', name: 'Application without owner', errors: 48 } },
    ...extra,
  };
}

function run(id: number, extra: Partial<Run> = {}): Run {
  return {
    id,
    uid: '019b0000-0000-7000-8000-000000000001',
    source: 'vc',
    source_label: 'vcenter-paris',
    state: 'planned',
    full: true,
    record_types: ['vm'],
    mode: 'auto',
    expected: { vm: 1204 },
    received: { vm: 1204 },
    counts: { records: 1204, create: 12, update: 40, missing: 3, unchanged: 1149 },
    message: null,
    started_by: 'service-account-vc',
    started_at: '2026-12-16T06:00:00Z',
    loaded_at: '2026-12-16T06:01:00Z',
    ended_at: null,
    stop_reason: 'more than 10% of the records are missing',
    ...extra,
  };
}

function source(code: string, silent: string | null, kind: Source['kind'] = 'push'): Source {
  return {
    id: 2, code, label: code.toUpperCase(), kind, connector: null, priority: 100, organization: null, subject: null, roles: [], enabled: true,
    on_missing: 'mark', missing_grace_runs: 2, stale_after_hours: null, stop_missing_pct: 10, stop_update_pct: null, stop_create_pct: null,
    stop_min_records_pct: 50, first_run_approved: true, row_version: 1, created_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z',
    last_run: null, silent_since: silent, config: null,
  };
}

class FakeHome implements Partial<HomeApi> {
  answer: HomeTodo | ApiError = todo();
  runs: Run[] = [run(12), run(9, { state: 'failed', stop_reason: null, message: 'the counts do not match', source_label: 'servers.csv', counts: {}, received: { row: 3 } })];
  sourceList: Source[] = [source('tanium', '2026-12-13T05:00:00Z'), source('vc', null), source('manual', '2026-12-01T00:00:00Z', 'manual')];
  todo(): Promise<HomeTodo> {
    return this.answer instanceof ApiError ? Promise.reject(this.answer) : Promise.resolve(this.answer);
  }
  runsToDo(limit: number): Promise<RunPage> {
    return Promise.resolve({ limit, offset: 0, more: false, items: this.runs });
  }
  sources(): Promise<Source[]> {
    return Promise.resolve(this.sourceList);
  }
}

function fakeAuth(roles: string[]) {
  const user = signal<Me | null>({ auth_mode: 'oidc', subject: 's-1', preferred_username: 'ana', name: 'Ana Example', roles });
  return {
    mode: signal<'open' | 'oidc'>('oidc'),
    status: signal('ready'),
    user,
    error: signal<string | null>(null),
    canWrite: computed(() => roles.some((r) => WRITER_ROLES.includes(r))),
    displayName: computed(() => user()?.name ?? ''),
    signOut: vi.fn(),
    signInAgain: vi.fn(),
  };
}

describe('the rows of To do', () => {
  it('gives one row per kind, each with the page of today that lists it, filtered', () => {
    const rows = todoRows(todo());
    expect(rows.map((r) => [r.label, r.count, r.route, r.query])).toEqual([
      ['Runs that need you', 4, '/sync-runs', { state: 'needs_action' }],
      ['Records to review', 7, '/sync-review', {}],
      ['Records to link', 12, '/records-to-link', {}],
      ['Possible duplicates', 4, '/duplicates', {}],
      ['Data quality errors', 131, '/quality', {}],
    ]);
    expect(rows[0].detail).toBe('2 waiting for approval, 1 held by the safety stop, 1 failed');
    expect(rows[4].detail).toBe('In 6 rules. The most: Application without owner (48).');
  });

  it('stops the counts of records at the bound: "1,000+"', () => {
    expect(boundedText(1001, 1000)).toBe('1,000+');
    expect(boundedText(1000, 1000)).toBe('1,000');
    expect(boundedText(7, 1000)).toBe('7');
    const rows = todoRows(todo({ to_review: 1001, to_link: 3, duplicates: 2000 }));
    expect(rows.map((r) => r.text)).toEqual(['4', '1,000+', '3', '2,000', '131']);
  });

    it('says it when nothing waits, and before the first data quality run', () => {
    const none = todo({ runs: { waiting: 0, held: 0, failed: 0 }, bound: 1000, to_review: 0, to_link: 0, duplicates: 0, quality: { day: '2026-12-16', errors: 0, rules: 0, worst: null } });
    expect(nothingToDo(none)).toBe(true);
    expect(nothingToDo(todo())).toBe(false);
    expect(runsText(none.runs)).toBe('');
    expect(qualityText(none.quality)).toBe('');
    expect(qualityText({ day: null, errors: 0, rules: 0, worst: null })).toBe('No data quality check has run yet.');
    expect(qualityText({ day: '2026-12-16', errors: 2, rules: 1, worst: null })).toBe('In 1 rule.');
  });
});

describe('the sentence of a run', () => {
  it('says the records, the plan and why it is held, as the UX plan', () => {
    expect(runSummary(run(12))).toBe('1,204 records: 12 to create, 40 to change, 3 missing. Held: more than 10% of the records are missing.');
    expect(runSummary(run(12, { stop_reason: null }))).toBe('1,204 records: 12 to create, 40 to change, 3 missing. It waits for approval.');
    expect(runSummary(run(12, { state: 'done', counts: { records: 3, created: 2, failed: 1 } }))).toBe('3 records: 2 created, 1 with an error.');
    expect(runSummary(run(12, { state: 'done', counts: { records: 1, unchanged: 1 } }))).toBe('1 record: nothing changed.');
    expect(runSummary(run(12, { state: 'failed', counts: {}, received: { vm: 2, host: 1 }, message: 'the counts do not match' }))).toBe(
      '3 records. The run failed: the counts do not match.',
    );
    expect(runSummary(run(12, { state: 'open', counts: {}, received: { vm: 5 } }))).toBe('Receiving records: 5 records so far.');
    expect(runSummary(run(12, { state: 'applying', progress: { done: 2, total: 5 } }))).toBe('1,204 records. Applying: batch 2 of 5.');
    expect(runSummary(run(12, { state: 'cancelled' }))).toBe('1,204 records. The run was cancelled.');
  });

  it('says why a run needs a person', () => {
    expect(needText(run(1))).toBe('held by the safety stop');
    expect(needText(run(1, { stop_reason: null }))).toBe('waiting for approval');
    expect(needText(run(1, { state: 'failed' }))).toBe('failed');
    expect(needText(run(1, { state: 'done' }))).toBeNull();
  });
});

describe('Platform on the Home of an administrator', () => {
  function job(id: number, finished: string, state: Job['state'] = 'failed'): Job {
    return {
      id, kind: 'recon.run', state, attempts: 3, max_attempts: 3, created_at: finished, created_by: 'scheduler', error: 'boom', finished_at: finished,
      heartbeat_at: null, locked_by: null, payload: {}, result: null, run_after: finished, schedule: null, started_at: finished, late: false,
    };
  }

  it('counts the jobs that failed in the last 24 hours', () => {
    const now = Date.parse('2026-12-16T12:00:00Z');
    const jobs = [job(1, '2026-12-16T11:00:00Z'), job(2, '2026-12-15T12:30:00Z'), job(3, '2026-12-15T11:00:00Z'), job(4, '2026-12-16T10:00:00Z', 'done')];
    expect(failedLastDay(jobs, now).map((j) => j.id)).toEqual([1, 2]);
    expect(failedText(0, false)).toBe('No job failed in the last 24 hours.');
    expect(failedText(1, false)).toBe('1 job failed in the last 24 hours.');
    expect(failedText(200, true)).toBe('At least 200 jobs failed in the last 24 hours.');
  });
});

async function openTodo(home: FakeHome) {
  TestBed.configureTestingModule({
    providers: [
      provideRouter(routes, withComponentInputBinding()),
      { provide: ApiService, useValue: {} as ApiService },
      { provide: HomeApi, useValue: home },
      { provide: Auth, useValue: fakeAuth(['importer']) },
    ],
  });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl('/todo', Todo);
  await settled(harness.fixture);
  return harness.routeNativeElement as HTMLElement;
}

describe('the page To do', () => {
  it('shows one row per kind with its count and a link to the page, then the runs and the silent sources', async () => {
    const el = await openTodo(new FakeHome());
    expect(el.querySelector('h1')?.textContent).toBe('To do');
    const rows = Array.from(el.querySelectorAll('#todo-table tbody tr'));
    expect(rows.map((r) => r.querySelector('th')?.textContent?.trim())).toEqual([
      'Runs that need you',
      'Records to review',
      'Records to link',
      'Possible duplicates',
      'Data quality errors',
    ]);
    expect(rows[0].querySelector('a')?.getAttribute('href')).toBe('/sync-runs?state=needs_action');
    expect(rows[0].querySelector('td.number')?.textContent?.trim()).toBe('4');
    expect(rows[2].querySelector('a')?.getAttribute('href')).toBe('/records-to-link');
    expect(rows[4].querySelector('td.number')?.textContent?.trim()).toBe('131');
    // Nothing is decided here: no button.
    expect(el.querySelector('button')).toBeNull();
    const runs = el.querySelector('#todo-run-list')?.textContent ?? '';
    expect(runs).toContain('Run 12 of vcenter-paris');
    expect(runs).toContain('1,204 records');
    expect(runs).toContain('held by the safety stop');
    expect(runs).toContain('the counts do not match');
    expect(el.querySelector('#todo-run-list a')?.getAttribute('href')).toBe('/sync-runs/12');
    const silent = el.querySelector('#todo-silent-list')?.textContent ?? '';
    expect(silent).toContain('TANIUM');
    expect(silent).toContain('no successful run since 2026-12-13 05:00 UTC');
    expect(silent).not.toContain('MANUAL');
    expect(silent).not.toContain('VC:');
  });

  it('shows "1,000+" above the bound of the counts of records', async () => {
    const home = new FakeHome();
    home.answer = todo({ to_link: 1001 });
    const el = await openTodo(home);
    expect(el.querySelector('#todo-table tr[data-kind=link] td.number')?.textContent?.trim()).toBe('1,000+');
    expect(el.querySelector('#todo-table tr[data-kind=review] td.number')?.textContent?.trim()).toBe('7');
  });

  it('shows the error of the counts in their part only', async () => {
    const home = new FakeHome();
    home.answer = new ApiError(500, 'boom');
    home.runs = [];
    home.sourceList = [];
    const el = await openTodo(home);
    expect(el.querySelector('#todo-counts [role=alert]')?.textContent).toContain('What waits for you');
    expect(el.querySelector('#todo-runs')?.textContent).toContain('No run needs you');
    expect(el.querySelector('#todo-silent')?.textContent).toContain('Every source that is on had a successful run recently');
  });
});

describe('the Home of Data care and of an administrator', () => {
  async function openHome(roles: string[], home: FakeHome) {
    TestBed.configureTestingModule({
      providers: [
        provideRouter(routes, withComponentInputBinding()),
        {
          provide: ApiService,
          useValue: { jobs: () => Promise.resolve([]) } as unknown as ApiService,
        },
        { provide: HomeApi, useValue: Object.assign(home, { myPerson: () => Promise.resolve(null) }) },
        { provide: Auth, useValue: fakeAuth(roles) },
        { provide: FeedsApi, useValue: { feeds: () => Promise.resolve([{ code: 'kev', label: 'CISA KEV', enabled: true, stale_since: '2026-12-10T00:00:00Z', last_success_at: '2026-12-09T00:00:00Z', last_import: null } as unknown as Feed]) } },
      ],
    });
    const harness = await RouterTestingHarness.create();
    await harness.navigateByUrl('/home');
    for (let i = 0; i < 4; i++) {
      await settled(harness.fixture);
    }
    return harness.routeNativeElement as HTMLElement;
  }

  it('starts with the To do counts as number links, then the runs that need the person', async () => {
    const el = await openHome(['importer'], new FakeHome());
    const tiles = Array.from(el.querySelectorAll('#home-todo-tiles .c-tile'));
    expect(tiles.map((t) => t.querySelector('.c-tile__label')?.textContent)).toEqual([
      'Runs that need you',
      'Records to review',
      'Records to link',
      'Possible duplicates',
      'Data quality errors',
    ]);
    const review = tiles[1].querySelector('a') as HTMLAnchorElement;
    expect(review.textContent).toBe('7');
    // The name of each number link holds what it counts (review of U15): "Records to review 7", not "7".
    expect(labelledName(review)).toBe('Records to review 7');
    expect(tiles.map((t) => labelledName(t.querySelector('a') as HTMLAnchorElement))).toEqual([
      'Runs that need you 4',
      'Records to review 7',
      'Records to link 12',
      'Possible duplicates 4',
      'Data quality errors 131',
    ]);
    expect(review.getAttribute('href')).toBe('/sync-review');
    expect(tiles[0].querySelector('a')?.getAttribute('href')).toBe('/sync-runs?state=needs_action');
    expect(el.querySelector('#home-run-list')?.textContent).toContain('Run 12 of vcenter-paris');
    expect(el.querySelector('#home-silent-list')?.textContent).toContain('TANIUM');
    expect(el.querySelector('#home-platform-section')).toBeNull();
  });

  it('shows "1,000+" above the bound of the counts of records', async () => {
    const home = new FakeHome();
    home.answer = todo({ to_review: 1001, to_link: 1000 });
    const el = await openHome(['importer'], home);
    const review = el.querySelector('#home-todo-tiles [data-tile=review] a') as HTMLAnchorElement;
    expect(review.textContent).toBe('1,000+');
    expect(labelledName(review)).toBe('Records to review 1,000+');
    expect(el.querySelector('#home-todo-tiles [data-tile=link] a')?.textContent).toBe('1,000');
  });

  it('says when nothing waits', async () => {
    const home = new FakeHome();
    home.answer = todo({ runs: { waiting: 0, held: 0, failed: 0 }, bound: 1000, to_review: 0, to_link: 0, duplicates: 0, quality: { day: null, errors: 0, rules: 0, worst: null } });
    const el = await openHome(['importer'], home);
    expect(el.querySelector('#home-todo-section')?.textContent).toContain('Nothing waits for you');
    expect(el.querySelector('#home-todo-tiles')).toBeNull();
  });

  it('gives an administrator "Platform" after the Data care blocks', async () => {
    const el = await openHome(['admin'], new FakeHome());
    const headings = Array.from(el.querySelectorAll('h2')).map((h) => h.textContent);
    expect(headings.slice(0, 4)).toEqual(['To do', 'Runs that need you', 'Sources with no recent successful run', 'Platform']);
    const platform = el.querySelector('#home-platform-section')?.textContent ?? '';
    expect(platform).toContain('No job failed in the last 24 hours.');
    expect(platform).toContain('CISA KEV: no successful import for 48 hours');
    expect(el.querySelector('#home-platform-jobs a')?.getAttribute('href')).toBe('/jobs?state=failed');
  });
});
