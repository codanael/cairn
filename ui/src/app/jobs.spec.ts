import { TestBed } from '@angular/core/testing';
import { provideRouter, withComponentInputBinding } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { Job, Schedule } from './api';
import { ApiError, ApiService, Change, JobQuery } from './api.service';
import { App } from './app';
import { routes } from './app.routes';
import { Jobs, describeRuns, stateText } from './jobs';
import { settled } from './testing';

function schedule(name: string, extra: Partial<Schedule> = {}): Schedule {
  return {
    name,
    kind: name,
    description: 'Delete finished jobs older than 30 days',
    payload: {},
    cron: '0 3 * * *',
    interval_seconds: null,
    enabled: true,
    next_run_at: '2026-12-09T03:00:00Z',
    last_run_at: null,
    updated_by: null,
    updated_at: '2026-12-08T10:00:00Z',
    last_job: null,
    ...extra,
  };
}

function job(id: number, extra: Partial<Job> = {}): Job {
  return {
    id,
    kind: 'cleanup_old_jobs',
    payload: {},
    state: 'done',
    attempts: 1,
    max_attempts: 3,
    run_after: '2026-12-08T10:00:00Z',
    locked_by: null,
    started_at: '2026-12-08T10:00:01Z',
    heartbeat_at: null,
    finished_at: '2026-12-08T10:00:02Z',
    result: { deleted: 0 },
    error: null,
    schedule: 'cleanup_old_jobs',
    created_by: 'scheduler',
    created_at: '2026-12-08T10:00:00Z',
    late: false,
    ...extra,
  };
}

/** The part of ApiService the Jobs page uses. */
class FakeJobsApi {
  scheduleList: Schedule[] | ApiError = [schedule('cleanup_old_jobs')];
  jobList: Job[] | ApiError = [];
  queries: JobQuery[] = [];
  writes: unknown[][] = [];
  writeError: ApiError | null = null;

  schedules(): Promise<Schedule[]> {
    return settle(this.scheduleList);
  }
  jobs(query: JobQuery): Promise<Job[]> {
    this.queries.push(query);
    return settle(this.jobList);
  }
  runSchedule(name: string, change: Change): Promise<Job> {
    this.writes.push(['run', name, change]);
    return this.writeError ? Promise.reject(this.writeError) : Promise.resolve(job(42, { state: 'queued', created_by: change.actor }));
  }
  setScheduleEnabled(name: string, enabled: boolean, change: Change): Promise<Schedule> {
    this.writes.push(['enabled', name, enabled, change]);
    return this.writeError ? Promise.reject(this.writeError) : Promise.resolve(schedule(name, { enabled, next_run_at: null }));
  }
}

function settle<T>(value: T | ApiError): Promise<T> {
  return value instanceof ApiError ? Promise.reject(value) : Promise.resolve(value);
}

async function open(api: FakeJobsApi, url = '/jobs') {
  localStorage.clear();
  localStorage.setItem('cairn.author', 'Ana');
  TestBed.configureTestingModule({
    providers: [provideRouter(routes, withComponentInputBinding()), { provide: ApiService, useValue: api }],
  });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl(url, Jobs);
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

function button(el: HTMLElement, label: string): HTMLButtonElement {
  const found = el.querySelector(`button[aria-label="${label}"]`);
  if (!(found instanceof HTMLButtonElement)) {
    throw new Error(`no button ${label}`);
  }
  return found;
}

describe('Jobs page', () => {
  it('lists the schedules and the recent jobs with their state and error', async () => {
    const api = new FakeJobsApi();
    api.scheduleList = [
      schedule('cleanup_old_jobs', { last_job: { id: 7, state: 'failed', created_at: '2026-12-08T03:00:00Z', finished_at: null, error: 'x' } }),
      schedule('refresh', { cron: null, interval_seconds: 900, enabled: false, next_run_at: null }),
    ];
    api.jobList = [job(8, { state: 'failed', attempts: 3, error: 'ValueError: days must be a whole number' }), job(7)];
    const { el } = await open(api);
    expect(el.querySelector('h1')?.textContent).toBe('Jobs');
    const rows = el.querySelectorAll('table')[0].querySelectorAll('tbody tr');
    expect(rows[0].textContent).toContain('Delete finished jobs older than 30 days');
    expect(rows[0].textContent).toContain('0 3 * * * (cron, UTC)');
    expect(rows[0].textContent).toContain('Failed');
    expect(rows[1].textContent).toContain('Every 15 minutes');
    expect(rows[1].textContent).toContain('Off');
    expect(button(el, 'Turn on refresh').textContent?.trim()).toBe('Turn on');
    const jobs = el.querySelectorAll('table')[1];
    expect(jobs.textContent).toContain('ValueError: days must be a whole number');
    expect(jobs.querySelector('tbody tr td.field-error')?.textContent).toBe('Failed');
    expect(api.queries[0]).toEqual({ state: undefined, kind: undefined, limit: 50 });
  });

  it('shows every time in UTC, as the cron expressions, and says so', async () => {
    const api = new FakeJobsApi();
    api.scheduleList = [
      schedule('cleanup_old_jobs', {
        next_run_at: '2026-12-09T03:00:00Z',
        last_job: { id: 7, state: 'done', created_at: '2026-12-08T23:30:00Z', finished_at: null, error: null },
      }),
    ];
    api.jobList = [job(7, { created_at: '2026-12-08T23:30:05Z', finished_at: '2026-12-08T23:59:59Z' })];
    const { el } = await open(api);
    const [schedules, jobs] = Array.from(el.querySelectorAll('table'));
    const texts = (t: HTMLTableElement, cells: string) => Array.from(t.querySelectorAll(cells)).map((c) => c.textContent?.trim());
    expect(texts(schedules, 'thead th')).toEqual(expect.arrayContaining(['Next run (UTC)', 'Last job (UTC)']));
    expect(texts(jobs, 'thead th')).toEqual(expect.arrayContaining(['Created (UTC)', 'Finished (UTC)']));
    expect(texts(schedules, 'tbody td')).toContain('2026-12-09 03:00');
    expect(schedules.textContent).toContain('2026-12-08 23:30');
    expect(texts(jobs, 'tbody td')).toEqual(expect.arrayContaining(['2026-12-08 23:30:05', '2026-12-08 23:59:59']));
  });

  it('turns a schedule off with the name given in this browser', async () => {
    const api = new FakeJobsApi();
    const { harness, el } = await open(api);
    button(el, 'Turn off cleanup_old_jobs').click();
    await settled(harness.fixture);
    expect(api.writes).toEqual([['enabled', 'cleanup_old_jobs', false, { actor: 'Ana' }]]);
    expect(el.querySelector('[role=status]')?.textContent).toContain('cleanup_old_jobs is off');
    expect(button(el, 'Turn on cleanup_old_jobs')).toBeTruthy();
  });

  it('runs a schedule now and shows the new job', async () => {
    const api = new FakeJobsApi();
    const { harness, el } = await open(api);
    api.jobList = [job(42, { state: 'queued', finished_at: null, created_by: 'Ana' })];
    button(el, 'Run cleanup_old_jobs now').click();
    await settled(harness.fixture);
    expect(api.writes[0]).toEqual(['run', 'cleanup_old_jobs', { actor: 'Ana' }]);
    expect(el.querySelector('[role=status]')?.textContent).toContain('Job 42 (cleanup_old_jobs) will start shortly.');
    expect(el.querySelectorAll('table')[1].textContent).toContain('Waiting');
  });

  it('after "Run now" on "Failed or late", says the new job is not in the list and links to every job', async () => {
    const api = new FakeJobsApi();
    const { harness, el } = await open(api, '/jobs?state=attention');
    button(el, 'Run cleanup_old_jobs now').click();
    await settled(harness.fixture);
    const notice = el.querySelector('[role=status]');
    expect(notice?.textContent).toContain('It is not in this list of jobs.');
    const link = notice?.querySelector('a#notice-all-jobs-link');
    expect(link?.textContent?.trim()).toBe('Show all jobs');
    expect(link?.getAttribute('href')).toBe('/jobs?state=all');
  });

  it('after "Run now" on every job, gives no link: the new job is in the list', async () => {
    const api = new FakeJobsApi();
    const { harness, el } = await open(api, '/jobs?state=all');
    api.jobList = [job(42, { state: 'queued', finished_at: null })];
    button(el, 'Run cleanup_old_jobs now').click();
    await settled(harness.fixture);
    expect(el.querySelector('[role=status]')?.textContent).toContain('Job 42');
    expect(el.querySelector('#notice-all-jobs-link')).toBeNull();
  });

  it('says when a change fails', async () => {
    const api = new FakeJobsApi();
    const { harness, el } = await open(api);
    api.writeError = new ApiError(404, 'schedule not found');
    button(el, 'Run cleanup_old_jobs now').click();
    await settled(harness.fixture);
    expect(el.querySelector('[role=alert]')?.textContent).toContain('The schedule cleanup_old_jobs no longer exists.');
  });

  it('filters the jobs by state and kind from the URL', async () => {
    const api = new FakeJobsApi();
    const { el } = await open(api, '/jobs?state=failed&kind=noop');
    expect(api.queries.at(-1)).toEqual({ state: 'failed', kind: 'noop', limit: 50 });
    expect(el.textContent).toContain('No jobs match.');
    const kinds = [...el.querySelectorAll('select')[1].querySelectorAll('option')].map((o) => o.value);
    expect(kinds).toContain('noop');
  });

  it('shows a message when the lists cannot be loaded', async () => {
    const api = new FakeJobsApi();
    api.scheduleList = new ApiError(500, '');
    api.jobList = new ApiError(null, '');
    const { el } = await open(api);
    const alerts = [...el.querySelectorAll('[role=alert]')].map((a) => a.textContent ?? '');
    expect(alerts).toContain('The schedules could not be loaded: the server answered with an error (500).');
    expect(alerts).toContain('The list of jobs could not be loaded: the server cannot be reached.');
  });
});

describe('Jobs words', () => {
  it('describes how often a schedule runs', () => {
    expect(describeRuns({ cron: '*/5 * * * *', interval_seconds: null })).toBe('*/5 * * * * (cron, UTC)');
    expect(describeRuns({ cron: null, interval_seconds: 3600 })).toBe('Every hour');
    expect(describeRuns({ cron: null, interval_seconds: 172800 })).toBe('Every 2 days');
    expect(describeRuns({ cron: null, interval_seconds: 45 })).toBe('Every 45 seconds');
  });

  it('says when a job waits to retry', () => {
    expect(stateText({ state: 'queued', attempts: 1, error: 'boom' })).toBe('Waiting to retry');
    expect(stateText({ state: 'queued', attempts: 0, error: null })).toBe('Waiting');
    expect(stateText({ state: 'running', error: null })).toBe('Running');
  });
});

describe('Main navigation', () => {
  it('links to the jobs page', async () => {
    TestBed.configureTestingModule({
      providers: [provideRouter(routes), { provide: ApiService, useValue: new FakeJobsApi() }],
    });
    const fixture = TestBed.createComponent(App);
    fixture.detectChanges();
    const nav = (fixture.nativeElement as HTMLElement).querySelector('nav[aria-label=Main]');
    expect(nav?.querySelector('a[href="/jobs"]')?.textContent).toBe('Jobs');
  });
});
