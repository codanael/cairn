import { Type, computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter, withComponentInputBinding } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { Job, Me, OrganizationNode, Run, RunPage, Schedule, Source, SourceIn, SourcePatch } from './api';
import { ApiError, ApiService, Change } from './api.service';
import { routes } from './app.routes';
import { Auth } from './auth';
import { ImportStart } from './import-start';
import { currentItem } from './nav-items';
import { ReconApi } from './recon-api';
import { SourceMapping } from './recon-rules';
import { SourceSchedule, SourceTestRun } from './source-guide';
import { hasFinishedRun, isCron } from './source-steps';
import { SourceDetail, SourceForm, Sources, nextRunText, scheduleName, sortedJson } from './sources';
import { whenDrawn } from './ui/later';
import { settled } from './testing';
import { PageIntro } from './ui/page-intro';

function source(code: string, extra: Partial<Source> = {}): Source {
  return {
    id: 2,
    code,
    label: code.toUpperCase(),
    kind: 'connector',
    connector: 'vcenter',
    priority: 100,
    organization: { id: 'org-it', name: 'IT' },
    subject: null,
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
    config: { settings: { url: 'https://vc' }, secret_name: 'vc-secret' },
    ...extra,
  };
}

function schedule(name: string, extra: Partial<Schedule> = {}): Schedule {
  return {
    name,
    kind: 'recon.collect',
    description: '',
    payload: { source: 'vc' },
    cron: '0 2 * * *',
    interval_seconds: null,
    enabled: true,
    next_run_at: null,
    last_run_at: null,
    updated_by: null,
    updated_at: '2026-12-09T10:00:00Z',
    last_job: null,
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
    expected: { host: 3 },
    received: { host: 3 },
    counts: { records: 3, create: 3 },
    message: null,
    started_by: 'source:vc',
    started_at: '2026-12-09T10:00:00Z',
    loaded_at: '2026-12-09T10:01:00Z',
    ended_at: null,
    ...extra,
  };
}

const TREE: OrganizationNode[] = [{ id: 'org-it', name: 'IT', parent_id: null, depth: 0, active: true, children: 0, teams: 0, people: 0 }];

class FakeRecon {
  one: Source = source('vc');
  list: Source[] = [source('vc'), source('feed', { kind: 'push', connector: null, config: null })];
  runList: Run[] = [];
  writes: unknown[][] = [];
  sources(): Promise<Source[]> {
    return Promise.resolve(this.list);
  }
  source(): Promise<Source> {
    return Promise.resolve(this.one);
  }
  runs(): Promise<RunPage> {
    return Promise.resolve({ items: this.runList, limit: 1, offset: 0, more: false });
  }
  createSource(body: SourceIn, change: Change): Promise<Source> {
    this.writes.push(['create', body, change]);
    return Promise.resolve(source(body.code));
  }
  updateSource(code: string, body: SourcePatch, change: Change): Promise<Source> {
    this.writes.push(['update', code, body, change]);
    this.one = source(code, { config: body.config ?? this.one.config, row_version: 4 });
    return Promise.resolve(this.one);
  }
  mapping() {
    return Promise.resolve({ source: 'vc', version: null, rows: [] });
  }
  ownerRules() {
    return Promise.resolve({ source: 'vc', rules: [] });
  }
}

class FakeJobs {
  list: Schedule[] = [];
  calls: unknown[][] = [];
  jobList: Job[] = [];
  /** How many calls of setScheduleEnabled fail before one works. */
  failEnabled = 0;
  jobs(): Promise<Job[]> {
    return Promise.resolve(this.jobList);
  }
  organizationTree(): Promise<OrganizationNode[]> {
    return Promise.resolve(TREE);
  }
  schedules(): Promise<Schedule[]> {
    return Promise.resolve(this.list);
  }
  runSchedule(name: string): Promise<Job> {
    this.calls.push(['run', name]);
    return Promise.resolve({ id: 9, state: 'queued', error: null } as Job);
  }
  setScheduleEnabled(name: string, enabled: boolean): Promise<Schedule> {
    this.calls.push(['enabled', name, enabled]);
    if (this.failEnabled > 0) {
      this.failEnabled--;
      return Promise.reject(new ApiError(503, 'The database is not reachable'));
    }
    this.list = this.list.map((one) => (one.name === name ? { ...one, enabled } : one));
    return Promise.resolve(schedule(name, { enabled }));
  }
}

function fakeAuth() {
  const user = signal<Me | null>(null);
  return {
    mode: signal('open'),
    status: signal('ready'),
    user,
    error: signal<string | null>(null),
    canWrite: computed(() => true),
    displayName: computed(() => ''),
    signOut: vi.fn(),
    signInAgain: vi.fn(),
  };
}

async function open<T>(url: string, component: Type<T>, recon = new FakeRecon(), jobs = new FakeJobs()) {
  localStorage.clear();
  localStorage.setItem('cairn.author', 'Ana');
  TestBed.configureTestingModule({
    providers: [
      provideRouter(routes, withComponentInputBinding()),
      { provide: ApiService, useValue: jobs },
      { provide: ReconApi, useValue: recon },
      { provide: Auth, useValue: fakeAuth() },
    ],
  });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl(url, component);
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement, recon, jobs };
}

function input(el: HTMLElement, selector: string, value: string): void {
  const field = el.querySelector(selector) as HTMLInputElement | HTMLSelectElement;
  field.value = value;
  field.dispatchEvent(new Event(field instanceof HTMLSelectElement ? 'change' : 'input'));
}

function button(el: HTMLElement, text: string): HTMLButtonElement | undefined {
  return Array.from(el.querySelectorAll('button')).find((b) => b.textContent?.includes(text));
}

/** Waits until `whenDrawn` of ui/later.ts has run what the page planned before. */
function drawn(): Promise<void> {
  return new Promise((resolve) => whenDrawn(resolve));
}

function fold(el: HTMLElement, id: string): HTMLDetailsElement {
  return el.querySelector(`#${id}`) as HTMLDetailsElement;
}

describe('Source form in groups (UX plan step U16)', () => {
  it('folds the groups of a new source, each with its defaults and one line of help', async () => {
    const { el } = await open('/sources/new', SourceForm);
    for (const id of ['fold-stop', 'fold-missing', 'fold-roles']) {
      expect(fold(el, id).open).toBe(false);
      expect(fold(el, id).querySelector('summary')?.textContent).toContain('Defaults:');
    }
    expect(fold(el, 'fold-stop').querySelector('summary')?.textContent).toContain('10% missing');
    expect(fold(el, 'fold-missing').querySelector('summary')?.textContent).toContain('after 2 full runs');
    expect(fold(el, 'fold-roles').querySelector('summary')?.textContent).toContain('importer');
    // The steps of "Add a source", at the first one.
    expect(el.querySelector('[aria-current="step"]')?.textContent).toContain('Source');
    expect(el.querySelectorAll('.c-steps__step').length).toBe(4);
  });

  it('opens a group that holds a value that is not the default, and says it changed', async () => {
    const recon = new FakeRecon();
    recon.one = source('vc', { stop_update_pct: 25, subject: 'sub-vc', config: { settings: { url: 'https://vc', schedule: '0 3 * * *' }, secret_name: null } });
    const { el } = await open('/sources/vc/edit', SourceForm, recon);
    expect(fold(el, 'fold-stop').open).toBe(true);
    expect(fold(el, 'fold-stop').querySelector('summary')?.textContent).toContain('Changed.');
    expect(fold(el, 'fold-missing').open).toBe(false);
    expect(fold(el, 'fold-roles').open).toBe(true);
    // The schedule is in the basic part, not in the settings.
    expect((el.querySelector('#s-schedule') as HTMLInputElement).value).toBe('0 3 * * *');
    expect((el.querySelector('#s-settings') as HTMLTextAreaElement).value).not.toContain('schedule');
  });

  it('opens a folded group with an error, and saves a new schedule in the settings', async () => {
    const recon = new FakeRecon();
    const { el, harness } = await open('/sources/vc/edit', SourceForm, recon);
    input(el, '#s-grace', '0');
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(fold(el, 'fold-missing').open).toBe(true);
    expect(recon.writes).toEqual([]);
    input(el, '#s-grace', '2');
    input(el, '#s-schedule', '30 1 * * *');
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    const [, , patch] = recon.writes[0] as [string, string, SourcePatch];
    expect(patch.config).toEqual({ settings: { url: 'https://vc', schedule: '30 1 * * *' }, secret_name: 'vc-secret' });
  });

  it('goes on with the mapping, in guide mode, after a new source is added', async () => {
    const { el, harness } = await open('/sources/new', SourceForm);
    input(el, '#s-code', 'vc-new');
    input(el, '#s-label', 'VC new');
    input(el, '#s-org', 'org-it');
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(TestBed.inject(Router).url).toBe('/sources/vc-new/mapping?guide=1');
  });
});

describe('Add a source: the steps after the first', () => {
  it('shows the step "Mapping" with a link to the test run, only in guide mode', async () => {
    const { el } = await open('/sources/vc/mapping?guide=1', SourceMapping);
    expect(el.querySelector('[aria-current="step"]')?.textContent).toContain('Mapping');
    const next = el.querySelector('a.c-btn--primary') as HTMLAnchorElement;
    expect(next.textContent).toContain('Next: Test run');
    expect(next.getAttribute('href')).toBe('/sources/vc/test-run');
    TestBed.resetTestingModule();
    const plain = await open('/sources/vc/mapping', SourceMapping);
    expect(plain.el.querySelector('.c-steps')).toBeNull();
  });

  it('starts the test run of a connector: the schedule is added turned off, then run once', async () => {
    const none = await open('/sources/vc/test-run', SourceTestRun);
    // The worker runs a connector as the client of its source: with no client subject, the page says so first.
    expect(none.el.querySelector('#test-run-subject')?.textContent).toContain('no client subject');
    expect(Array.from(none.el.querySelectorAll('button')).some((b) => b.textContent?.includes('Start the test run'))).toBe(false);
    TestBed.resetTestingModule();
    const withSubject = new FakeRecon();
    withSubject.one = source('vc', { subject: 'sub-vc' });
    const { el, harness, recon, jobs } = await open('/sources/vc/test-run', SourceTestRun, withSubject);
    expect(el.querySelector('[aria-current="step"]')?.textContent).toContain('Test run');
    expect(el.textContent).toContain('No run yet.');
    (Array.from(el.querySelectorAll('button')).find((b) => b.textContent?.includes('Start the test run')) as HTMLButtonElement).click();
    await settled(harness.fixture);
    const [, code, patch] = recon.writes[0] as [string, string, SourcePatch];
    expect(code).toBe('vc');
    expect(patch).toEqual({ config: { settings: { url: 'https://vc', schedule: '0 2 * * *' }, secret_name: 'vc-secret' }, row_version: 3 });
    expect(jobs.calls).toEqual([
      ['enabled', 'recon_collect_vc', false],
      ['run', 'recon_collect_vc'],
    ]);
    expect(el.querySelector('[role="status"]')?.textContent).toContain('queue of jobs');
    // The run is planned: its plan shows, with a link to its page.
    recon.runList = [run(7)];
    (Array.from(el.querySelectorAll('button')).find((b) => b.textContent?.includes('Check again')) as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(el.querySelector('#test-run-state')?.textContent).toContain('Run 7');
    expect(el.querySelector('#test-run-state')?.textContent).toContain('3 to create');
    expect(el.querySelector('a[href="/sync-runs/7"]')).not.toBeNull();
    expect(el.querySelector('a[href="/sources/vc/schedule"]')?.textContent).toContain('Next: Schedule');
  });

  it('says how a push source sends its test run, with no button', async () => {
    const recon = new FakeRecon();
    recon.one = source('feed', { kind: 'push', connector: null, config: null });
    const { el } = await open('/sources/feed/test-run', SourceTestRun, recon);
    expect(el.textContent).toContain('POST /sources/feed/runs');
    expect(Array.from(el.querySelectorAll('button')).some((b) => b.textContent?.includes('Start the test run'))).toBe(false);
  });

  it('saves the schedule and turns it on at the last step; a wrong one is refused first', async () => {
    const recon = new FakeRecon();
    recon.one = source('vc', { config: { settings: { url: 'https://vc', schedule: '0 2 * * *' }, secret_name: null } });
    const jobs = new FakeJobs();
    jobs.list = [schedule('recon_collect_vc', { enabled: false })];
    const { el, harness } = await open('/sources/vc/schedule', SourceSchedule, recon, jobs);
    expect((el.querySelector('#g-schedule') as HTMLInputElement).value).toBe('0 2 * * *');
    input(el, '#g-schedule', 'every day');
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(el.querySelector('#e-g-schedule')?.textContent).toContain('5 fields');
    expect(recon.writes).toEqual([]);
    input(el, '#g-schedule', '0 4 * * 1');
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    const [, , patch] = recon.writes[0] as [string, string, SourcePatch];
    expect(patch.config?.settings).toEqual({ url: 'https://vc', schedule: '0 4 * * 1' });
    expect(jobs.calls).toEqual([['enabled', 'recon_collect_vc', true]]);
    expect(el.querySelector('[role="status"]')?.textContent).toContain('saved and on');
    expect(el.querySelectorAll('.c-steps__step--done').length).toBe(4);
  });
});

describe('Sources list: last run, state, next run', () => {
  it('shows the next run of a connector from its schedule, and who starts the others', async () => {
    const jobs = new FakeJobs();
    jobs.list = [schedule('recon_collect_vc', { next_run_at: '2026-12-10T02:00:00Z' })];
    const { el } = await open('/sources', Sources, new FakeRecon(), jobs);
    const heads = Array.from(el.querySelectorAll('thead th')).map((t) => t.textContent?.trim());
    expect(heads).toEqual(['Source', 'Kind', 'Last run (UTC)', 'State', 'Next run (UTC)']);
    const rows = Array.from(el.querySelectorAll('tbody tr')).map((r) => r.textContent ?? '');
    expect(rows[0]).toContain('2026-12-10 02:00');
    expect(rows[0]).toContain('No run yet');
    expect(rows[1]).toContain('When its client sends');
  });

  it('words the next run and the name of a schedule', () => {
    const on = source('vc');
    expect(nextRunText(on, undefined)).toBe('No schedule');
    expect(nextRunText(on, schedule('x', { enabled: false }))).toBe('None: the schedule is off');
    expect(nextRunText(on, schedule('x'))).toBe('0 2 * * * (cron)');
    expect(nextRunText({ ...on, enabled: false }, schedule('x'))).toBe('None: the source is off');
    expect(nextRunText({ kind: 'file', enabled: true }, undefined)).toBe('When a person imports a file');
    expect(scheduleName('vc-dc-1')).toBe('recon_collect_vc_dc_1');
    expect(isCron('0 2 * * *')).toBe(true);
    expect(isCron('0 2 * *')).toBe(false);
    expect(sortedJson({ b: 1, a: { d: 2, c: 3 } })).toBe(sortedJson({ a: { c: 3, d: 2 }, b: 1 }));
  });
});

describe('One entry "Import"', () => {
  it('asks what the file is, and opens one of the two imports of before', async () => {
    const { el } = await open('/import/start', ImportStart);
    expect(el.querySelector('h1')?.textContent).toBe('Import');
    expect(el.querySelector('h2')?.textContent).toBe('What do you have?');
    const links = Array.from(el.querySelectorAll('.c-import-start a')).map((a) => [a.textContent?.trim(), a.getAttribute('href')]);
    expect(links).toEqual([
      ['A file with our column names', '/import'],
      ['A file with other columns', '/import/file'],
    ]);
  });

  it('keeps the link "Import" of the navigation current on the two imports', () => {
    expect(currentItem('/import/start')?.label).toBe('Import');
    expect(currentItem('/import')?.label).toBe('Import');
    expect(currentItem('/import/file?run=3')?.label).toBe('Import');
  });
});

describe('PageIntro', () => {
  it('says what the page decides, an example, and that most teams never change it', () => {
    const fixture = TestBed.createComponent(PageIntro);
    fixture.componentRef.setInput('decides', 'Which item a record is.');
    fixture.componentRef.setInput('example', 'A server by its serial number.');
    fixture.detectChanges();
    const text = (fixture.nativeElement as HTMLElement).textContent ?? '';
    expect(text).toContain('Which item a record is.');
    expect(text).toContain('A server by its serial number.');
    expect(text).toContain('Most teams never change this.');
  });
});

describe('Add a source: review of U16', () => {
  it('turns the schedule off on a second try when the first try added it and failed to turn it off', async () => {
    const recon = new FakeRecon();
    recon.one = source('vc', { subject: 'sub-vc' });
    const jobs = new FakeJobs();
    jobs.failEnabled = 1;
    // The database adds the schedule, turned on, with the setting (migration 0040).
    const update = recon.updateSource.bind(recon);
    recon.updateSource = async (code, body, change) => {
      jobs.list = [schedule(scheduleName(code), { enabled: true })];
      recon.one = { ...(await update(code, body, change)), subject: 'sub-vc' };
      return recon.one;
    };
    const { el, harness } = await open('/sources/vc/test-run', SourceTestRun, recon, jobs);
    button(el, 'Start the test run')?.click();
    await settled(harness.fixture);
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('The test run');
    expect(jobs.calls).toEqual([['enabled', 'recon_collect_vc', false]]);
    // Second try: the setting is there now, but the schedule is still on: it is turned off before the run.
    button(el, 'Start the test run')?.click();
    await settled(harness.fixture);
    expect(recon.writes.length).toBe(1);
    expect(jobs.calls).toEqual([
      ['enabled', 'recon_collect_vc', false],
      ['enabled', 'recon_collect_vc', false],
      ['run', 'recon_collect_vc'],
    ]);
    expect(jobs.list[0].enabled).toBe(false);
  });

  it('keeps the job of the test run: no second start while it waits, and its error once it failed', async () => {
    const recon = new FakeRecon();
    recon.one = source('vc', { subject: 'sub-vc', config: { settings: { url: 'https://vc', schedule: '0 2 * * *' }, secret_name: null } });
    const jobs = new FakeJobs();
    jobs.list = [schedule('recon_collect_vc', { enabled: false })];
    const { el, harness } = await open('/sources/vc/test-run', SourceTestRun, recon, jobs);
    button(el, 'Start the test run')?.click();
    await settled(harness.fixture);
    // The schedule is off already: it is not changed; the job is queued, and the button is gone.
    expect(jobs.calls).toEqual([['run', 'recon_collect_vc']]);
    expect(button(el, 'Start the test run')).toBeUndefined();
    expect(el.querySelector('#test-run-job')?.textContent).toContain('The job 9 of the test run is in the queue');
    jobs.jobList = [{ id: 9, state: 'failed', error: 'vCenter refused the sign-in' } as Job];
    button(el, 'Check again')?.click();
    await settled(harness.fixture);
    const job = el.querySelector('#test-run-job');
    expect(job?.getAttribute('role')).toBe('alert');
    expect(job?.textContent).toContain('failed');
    expect(job?.textContent).toContain('vCenter refused the sign-in');
    expect(button(el, 'Start the test run')).not.toBeUndefined();
  });

  it('shows the latest job of the schedule when a person comes back, before any run', async () => {
    const recon = new FakeRecon();
    recon.one = source('vc', { subject: 'sub-vc', config: { settings: { url: 'https://vc', schedule: '0 2 * * *' }, secret_name: null } });
    const jobs = new FakeJobs();
    jobs.list = [schedule('recon_collect_vc', { enabled: false, last_job: { id: 4, state: 'running', error: null, created_at: '', finished_at: null } })];
    const { el } = await open('/sources/vc/test-run', SourceTestRun, recon, jobs);
    expect(el.querySelector('#test-run-job')?.textContent).toContain('The job 4 of the test run is running');
    expect(button(el, 'Start the test run')).toBeUndefined();
  });

  it('warns, with no button, when the connector source is turned off', async () => {
    const recon = new FakeRecon();
    recon.one = source('vc', { subject: 'sub-vc', enabled: false });
    const { el } = await open('/sources/vc/test-run', SourceTestRun, recon);
    expect(el.querySelector('#test-run-off')?.textContent).toContain('turned off');
    expect(el.querySelector('#test-run-off a')?.getAttribute('href')).toBe('/sources/vc/edit');
    expect(button(el, 'Start the test run')).toBeUndefined();
  });

  it('leads back to the steps from the page of the source: its schedule, and the test run until a run is done', async () => {
    const jobs = new FakeJobs();
    jobs.list = [schedule('recon_collect_vc', { enabled: false })];
    const { el } = await open('/sources/vc', SourceDetail, new FakeRecon(), jobs);
    expect(el.querySelector('#source-schedule')?.textContent).toContain('Off.');
    expect(el.querySelector('#source-schedule a')?.getAttribute('href')).toBe('/sources/vc/schedule');
    expect(el.querySelector('#source-test-run')?.getAttribute('href')).toBe('/sources/vc/test-run');
    TestBed.resetTestingModule();
    const done = new FakeRecon();
    done.runList = [run(7, { state: 'done' })];
    const on = new FakeJobs();
    on.list = [schedule('recon_collect_vc')];
    const page = await open('/sources/vc', SourceDetail, done, on);
    expect(page.el.querySelector('#source-schedule')?.textContent).toContain('0 2 * * * (cron, UTC), on.');
    expect(page.el.querySelector('#source-schedule a')?.textContent).toContain('Change the schedule');
    expect(page.el.querySelector('#source-test-run')).toBeNull();
    expect(hasFinishedRun([run(1, { state: 'failed' })])).toBe(false);
  });

  it('checks the schedule of the edit form, and says when the schedule is off', async () => {
    const recon = new FakeRecon();
    recon.one = source('vc', { config: { settings: { url: 'https://vc', schedule: '0 3 * * *' }, secret_name: null } });
    const jobs = new FakeJobs();
    jobs.list = [schedule('recon_collect_vc', { enabled: false })];
    const { el, harness } = await open('/sources/vc/edit', SourceForm, recon, jobs);
    expect(el.querySelector('#h-s-schedule-off')?.textContent).toContain('The schedule is off');
    expect(el.querySelector('#h-s-schedule-off a')?.getAttribute('href')).toBe('/sources/vc/schedule');
    input(el, '#s-schedule', 'every night');
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    await drawn();
    const field = el.querySelector('#s-schedule') as HTMLInputElement;
    expect(field.getAttribute('aria-invalid')).toBe('true');
    expect(field.getAttribute('aria-describedby')).toBe('e-s-schedule');
    expect(el.querySelector('#e-s-schedule')?.textContent).toContain('5 fields');
    expect(document.activeElement?.id).toBe('s-schedule');
    expect(recon.writes).toEqual([]);
    input(el, '#s-schedule', '');
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    // An empty schedule is fine: the form is saved (and the page of the source opens).
    const [, , patch] = recon.writes[0] as [string, string, SourcePatch];
    expect(patch.config?.settings).toEqual({ url: 'https://vc' });
  });
});
