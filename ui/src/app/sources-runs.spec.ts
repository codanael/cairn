import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter, withComponentInputBinding } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { Me, Run, RunPage, Source } from './api';
import { ApiError, ApiService, Change } from './api.service';
import { routes } from './app.routes';
import { Auth, WRITER_ROLES } from './auth';
import { ReconApi } from './recon-api';
import { SourceDetail, mayManageRuns, runActionError } from './sources';
import { settled } from './testing';

function source(extra: Partial<Source> = {}): Source {
  return {
    id: 2,
    code: 'vc',
    label: 'VC',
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
    state: 'planned',
    full: true,
    record_types: ['vm'],
    mode: 'auto',
    expected: { vm: 2 },
    received: { vm: 2 },
    counts: {},
    message: null,
    started_by: 'service-account-vc',
    started_at: '2026-12-09T10:00:00Z',
    loaded_at: '2026-12-09T10:01:00Z',
    ended_at: null,
    ...extra,
  };
}

class FakeRecon {
  one: Source = source();
  runList: Run[] = [];
  calls: unknown[][] = [];
  failure: ApiError | null = null;

  source(): Promise<Source> {
    return Promise.resolve(this.one);
  }
  runs(): Promise<RunPage> {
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

async function open(recon: FakeRecon, roles: string[] | null = null) {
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
  await harness.navigateByUrl('/sources/vc', SourceDetail);
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

function button(el: HTMLElement, label: string): HTMLButtonElement | null {
  return el.querySelector(`button[aria-label="${label}"]`);
}

describe('Runs of a source: approve and cancel', () => {
  it('lets an administrator approve a planned run that waits, with the reason it waits', async () => {
    const recon = new FakeRecon();
    recon.runList = [run(7, { stop_reason: 'the first run of a source waits for an administrator: approve or cancel it' })];
    const { el, harness } = await open(recon, ['admin']);
    expect(el.querySelector('#runs')?.textContent).toContain('the first run of a source waits for an administrator');
    button(el, 'Approve run 7')?.click();
    await settled(harness.fixture);
    expect(recon.calls).toEqual([['approve', 7, { actor: '' }]]);
    expect(el.querySelector('[role="status"]')?.textContent).toContain('Run 7 is approved');
  });

  it('asks once more before a run is cancelled, and shows how far a run that applies is', async () => {
    const recon = new FakeRecon();
    recon.runList = [run(8, { state: 'applying', progress: { done: 3, total: 10 } })];
    const { el, harness } = await open(recon);
    expect(el.querySelector('#runs')?.textContent).toContain('Batch 3 of 10');
    expect(button(el, 'Approve run 8')).toBeNull();
    button(el, 'Cancel run 8')?.click();
    await settled(harness.fixture);
    expect(recon.calls).toEqual([]);
    const sure = Array.from(el.querySelectorAll('#runs button')).find((b) => b.textContent?.trim() === 'Cancel the run');
    (sure as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(recon.calls).toEqual([['cancel', 8, { actor: 'Ana' }]]);
    expect(el.querySelector('[role="status"]')?.textContent).toContain('Run 8 is cancelled');
  });

  it('offers an importer no approval of the first run of a source, and says why a change is refused', async () => {
    const recon = new FakeRecon();
    recon.runList = [run(9)];
    const first = await open(recon, ['importer']);
    expect(button(first.el, 'Approve run 9')).toBeNull();
    expect(button(first.el, 'Cancel run 9')).not.toBeNull();
    TestBed.resetTestingModule();
    recon.one = source({ first_run_approved: true });
    recon.failure = new ApiError(422, 'the run is done: only a planned run can be approved');
    const { el, harness } = await open(recon, ['importer']);
    button(el, 'Approve run 9')?.click();
    await settled(harness.fixture);
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('only a planned run can be approved');
  });

  it('shows no actions to a user who only reads', async () => {
    const recon = new FakeRecon();
    recon.runList = [run(10)];
    const { el } = await open(recon, ['product-owner']);
    expect(el.querySelector('#runs button')).toBeNull();
  });

  it('words the errors and the rights plainly', () => {
    expect(runActionError(3, null, '')).toContain('cannot be reached');
    expect(runActionError(3, 403, 'only an administrator approves the first run of a source')).toBe(
      'You may not change run 3: only an administrator approves the first run of a source.',
    );
    expect(runActionError(3, 404, '')).toContain('no longer exists');
    expect(runActionError(3, 500, '')).toContain('(500)');
    expect(mayManageRuns({ mode: signal('open'), user: signal(null) } as never)).toBe(true);
    expect(mayManageRuns({ mode: signal('oidc'), user: signal({ roles: ['risk-manager'] }) } as never)).toBe(false);
  });
});
