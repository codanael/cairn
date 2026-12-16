import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { convertToParamMap, provideRouter, Router, withComponentInputBinding } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { Me, Run, RunChangeSets, RunItemPage, RunPage, Source } from './api';
import { ApiService } from './api.service';
import { routes } from './app.routes';
import { Auth, WRITER_ROLES } from './auth';
import { ReconApi, RunQuery } from './recon-api';
import { SyncRun, SyncRuns, defaultRunState, runFiltersOf } from './sync-runs';
import { settled } from './testing';

// UX plan step U15: the filter "Needs action" of Sync runs (the default of Data care and of an administrator, in the
// address, "all" one click away) and the sentence at the top of a run.

function run(id: number, extra: Partial<Run> = {}): Run {
  return {
    id, uid: '019b0000-0000-7000-8000-000000000001', source: 'vc', source_label: 'vCenter DC1', state: 'planned', full: true, record_types: ['vm'],
    mode: 'auto', expected: { vm: 1204 }, received: { vm: 1204 }, counts: { records: 1204, create: 12, update: 40, missing: 3 }, message: null,
    started_by: 'sa', started_at: '2026-12-16T06:00:00Z', loaded_at: null, ended_at: null, stop_reason: 'more than 10% of the records are missing', ...extra,
  };
}

class FakeRecon {
  queries: RunQuery[] = [];
  sources(): Promise<Source[]> {
    return Promise.resolve([]);
  }
  source(): Promise<Source> {
    return Promise.reject(new Error('none'));
  }
  runs(query: RunQuery): Promise<RunPage> {
    this.queries.push(query);
    return Promise.resolve({ items: query.needs_action ? [] : [run(7, { state: 'done', stop_reason: null })], limit: 50, offset: 0, more: false });
  }
  run(): Promise<Run | null> {
    return Promise.resolve(run(12));
  }
  runItems(): Promise<RunItemPage> {
    return Promise.resolve({ run_id: 12, items: [], limit: 100, offset: 0, more: false });
  }
  runChangeSets(): Promise<RunChangeSets> {
    return Promise.resolve({ run_id: 12, change_sets: [] });
  }
}

function fakeAuth(roles: string[] | null) {
  const user = signal<Me | null>(roles === null ? null : { auth_mode: 'oidc', subject: 's-1', preferred_username: 'ana', name: 'Ana', roles });
  return {
    mode: signal(roles === null ? 'open' : 'oidc'),
    status: signal('ready'),
    user,
    error: signal<string | null>(null),
    canWrite: computed(() => roles === null || roles.some((r) => WRITER_ROLES.includes(r))),
    displayName: computed(() => 'Ana'),
    signOut: vi.fn(),
    signInAgain: vi.fn(),
  };
}

async function open(recon: FakeRecon, url: string, roles: string[] | null) {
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

describe('the filter "Needs action" of Sync runs', () => {
  it('reads the address, with the default of the person', () => {
    expect(runFiltersOf(convertToParamMap({}), 'needs_action').state).toBe('needs_action');
    expect(runFiltersOf(convertToParamMap({})).state).toBe('all');
    expect(runFiltersOf(convertToParamMap({ state: 'all' }), 'needs_action').state).toBe('all');
    expect(runFiltersOf(convertToParamMap({ state: 'failed' }), 'needs_action').state).toBe('failed');
    expect(runFiltersOf(convertToParamMap({ state: 'odd' }), 'needs_action').state).toBe('needs_action');
    expect(defaultRunState(['data-care'])).toBe('needs_action');
    expect(defaultRunState(['administrator'])).toBe('needs_action');
    expect(defaultRunState(['editor'])).toBe('all');
    expect(defaultRunState(['everything'])).toBe('all');
  });

  it('is the default of Data care, and "all" is one click away, in the address', async () => {
    const recon = new FakeRecon();
    const { el, harness } = await open(recon, '/sync-runs', ['importer']);
    expect(recon.queries.at(-1)).toEqual({ needs_action: true, limit: 50, offset: 0 });
    expect((el.querySelector('select[name="state"]') as HTMLSelectElement).value).toBe('needs_action');
    expect(el.querySelector('#all-runs')?.textContent).toContain('No run needs action');
    const all = el.querySelector('#all-runs-link') as HTMLAnchorElement;
    expect(all.getAttribute('href')).toBe('/sync-runs?state=all');
    all.click();
    await settled(harness.fixture);
    expect(TestBed.inject(Router).url).toBe('/sync-runs?state=all');
    expect(recon.queries.at(-1)).toEqual({ limit: 50, offset: 0 });
    expect(el.querySelector('#needs-action-link')?.getAttribute('href')).toBe('/sync-runs?state=needs_action');
  });

  it('keeps every run by default for the other profiles and with sign-in off', async () => {
    const recon = new FakeRecon();
    await open(recon, '/sync-runs', ['product-owner']);
    expect(recon.queries.at(-1)).toEqual({ limit: 50, offset: 0 });
    TestBed.resetTestingModule();
    const open2 = new FakeRecon();
    const { el } = await open(open2, '/sync-runs?state=needs_action', null);
    expect(open2.queries.at(-1)).toEqual({ needs_action: true, limit: 50, offset: 0 });
    expect((el.querySelector('select[name="state"]') as HTMLSelectElement).value).toBe('needs_action');
  });
});

describe('the page of a run', () => {
  it('starts with one sentence: the records, the plan and why it waits', async () => {
    const { el } = await open(new FakeRecon(), '/sync-runs/12', ['importer']);
    expect(el.querySelector('#run-summary')?.textContent).toBe(
      '1,204 records: 12 to create, 40 to change, 3 missing. Held: more than 10% of the records are missing.',
    );
  });

  it('links back to every run, not to the runs that need action (review of U15)', async () => {
    const { el } = await open(new FakeRecon(), '/sync-runs/12', ['importer']);
    expect(el.querySelector('.c-back a')?.getAttribute('href')).toBe('/sync-runs?state=all');
  });
});
