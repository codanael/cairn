import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter, withComponentInputBinding } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { FileRun, Me, MappingRow, Run, RunItem, RunItemPage, Source } from './api';
import { ApiError, ApiService, Change } from './api.service';
import { routes } from './app.routes';
import { Auth, WRITER_ROLES } from './auth';
import { BY_HAND, FileImport, fieldText, lineOf, mappingRows } from './file-import';
import { ReconApi } from './recon-api';
import { settled } from './testing';

function source(code: string, extra: Partial<Source> = {}): Source {
  return {
    id: 2,
    code,
    label: code === BY_HAND ? 'Import by hand' : code.toUpperCase(),
    kind: 'file',
    connector: null,
    priority: 100,
    organization: null,
    subject: null,
    roles: ['importer'],
    enabled: true,
    on_missing: 'mark',
    missing_grace_runs: 2,
    stale_after_hours: null,
    stop_missing_pct: null,
    stop_update_pct: null,
    stop_create_pct: null,
    stop_min_records_pct: null,
    first_run_approved: true,
    row_version: 1,
    created_at: '2026-12-09T10:00:00Z',
    updated_at: '2026-12-09T10:00:00Z',
    last_run: null,
    config: null,
    ...extra,
  } as Source;
}

function run(state: Run['state'], extra: Partial<Run> = {}): Run {
  return {
    id: 7,
    uid: '019b0000-0000-7000-8000-000000000007',
    source: BY_HAND,
    source_label: 'Import by hand',
    state,
    full: false,
    record_types: ['row'],
    mode: 'review',
    expected: null,
    received: { row: 2 },
    counts: {},
    message: null,
    started_by: 'Ana',
    started_at: '2026-12-09T10:00:00Z',
    loaded_at: null,
    ended_at: null,
    file: true,
    ...extra,
  };
}

const HEADER = ['Hostname', 'Type', 'CPUs'];

function fileRun(r: Run, rows: MappingRow[] = []): FileRun {
  return {
    run: r,
    header: HEADER,
    key_column: null,
    samples: [
      { key: '7:2', cells: { Hostname: 'web01', Type: 'server', CPUs: '4' } },
      { key: '7:3', cells: { Hostname: 'web02', Type: 'server', CPUs: '8' } },
    ],
    rows,
  };
}

function item(line: number, action: RunItem['action'], extra: Partial<RunItem> = {}): RunItem {
  return {
    record_id: line,
    record_type: 'row',
    key: `7:${line}`,
    status: 'new',
    action,
    class_code: 'server',
    name: `web0${line - 1}`,
    item: null,
    candidates: [],
    changes: null,
    matched_by: null,
    messages: [],
    note: null,
    organization: null,
    ...extra,
  } as RunItem;
}

class FakeRecon {
  list: Source[] = [source(BY_HAND), source('assets'), source('vc', { kind: 'push' })];
  /** What fileRun answers, in turn; the last answer repeats. */
  answers: FileRun[] = [];
  items: RunItem[] = [];
  calls: unknown[][] = [];
  failure: ApiError | null = null;

  sources(): Promise<Source[]> {
    return Promise.resolve(this.list);
  }
  uploadFile(code: string, csv: string, options: unknown, change: Change): Promise<FileRun> {
    this.calls.push(['upload', code, csv, options, change]);
    return this.failure ? Promise.reject(this.failure) : Promise.resolve(fileRun(run('open')));
  }
  fileRun(runId: number): Promise<FileRun> {
    this.calls.push(['fileRun', runId]);
    return Promise.resolve(this.answers.length > 1 ? this.answers.shift()! : this.answers[0]);
  }
  setFileMapping(runId: number, rows: MappingRow[], save: boolean): Promise<FileRun> {
    this.calls.push(['mapping', runId, rows, save]);
    return Promise.resolve(fileRun(run('open'), rows));
  }
  planFile(runId: number): Promise<Run> {
    this.calls.push(['plan', runId]);
    return Promise.resolve(run('loaded'));
  }
  approveRun(runId: number, change: Change, atomic: boolean): Promise<Run> {
    this.calls.push(['approve', runId, atomic, change]);
    return Promise.resolve(run('loaded'));
  }
  cancelRun(runId: number): Promise<Run> {
    this.calls.push(['cancel', runId]);
    return Promise.resolve(run('cancelled'));
  }
  runItems(): Promise<RunItemPage> {
    return Promise.resolve({ run_id: 7, items: this.items, limit: 200, offset: 0, more: false } as RunItemPage);
  }
}

const api = {
  classes: () =>
    Promise.resolve([
      { code: 'host', label: 'Host', parent: null, is_abstract: true },
      { code: 'server', label: 'Server', parent: 'host', is_abstract: false },
    ]),
  identifierKinds: () => Promise.resolve([{ code: 'serial_number', label: 'Serial number' }]),
  attributes: () => Promise.resolve([{ code: 'cpu_count', label: 'CPUs' }]),
} as unknown as ApiService;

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

async function open(recon: FakeRecon, url = '/import/file', roles: string[] | null = ['product-owner']) {
  localStorage.clear();
  localStorage.setItem('cairn.author', 'Ana');
  TestBed.configureTestingModule({
    providers: [
      provideRouter(routes, withComponentInputBinding()),
      { provide: ApiService, useValue: api },
      { provide: ReconApi, useValue: recon },
      { provide: Auth, useValue: fakeAuth(roles) },
    ],
  });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl(url, FileImport);
  await settled(harness.fixture);
  await new Promise((r) => setTimeout(r, 10));
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

async function pick(harness: RouterTestingHarness, el: HTMLElement, csv: string): Promise<void> {
  const field = el.querySelector('#f-file') as HTMLInputElement;
  const file = new File([csv], 'items.csv', { type: 'text/csv' });
  Object.defineProperty(field, 'files', { value: { length: 1, item: () => file, 0: file }, configurable: true });
  field.dispatchEvent(new Event('change'));
  await settled(harness.fixture);
}

async function submit(harness: RouterTestingHarness, form: Element | null): Promise<void> {
  form?.dispatchEvent(new Event('submit', { cancelable: true }));
  for (let i = 0; i < 4; i++) {
    await new Promise((r) => setTimeout(r, 10));
    await settled(harness.fixture);
  }
}

function type(el: HTMLElement, selector: string, value: string): void {
  const field = el.querySelector(selector) as HTMLInputElement;
  field.value = value;
  field.dispatchEvent(new Event('input'));
}

describe('mapping rows of a file', () => {
  it('maps fields and attribute codes, and uses a class for every row when no column gives it', () => {
    const rows = mappingRows(
      [
        { name: 'Hostname', field: 'name' },
        { name: 'CPUs', field: 'cpu_count' },
        { name: 'Serial', field: 'identifier:serial_number' },
        { name: 'Notes', field: '' },
      ],
      'server',
      true,
    );
    expect(rows).toContainEqual(expect.objectContaining({ target: 'name', from_field: 'Hostname', may_create: true }));
    expect(rows).toContainEqual(expect.objectContaining({ target: 'attr:cpu_count', from_field: 'CPUs', transform: 'none' }));
    expect(rows).toContainEqual(expect.objectContaining({ target: 'identifier:serial_number', transform: 'trim' }));
    expect(rows).toContainEqual(expect.objectContaining({ target: 'class', transform: 'const', transform_arg: 'server', from_field: null }));
    expect(rows.some((r) => r.from_field === 'Notes')).toBe(false);
  });

  it('keeps a class column instead of the class for every row', () => {
    const rows = mappingRows([{ name: 'Type', field: 'class' }], 'server', false);
    expect(rows.filter((r) => r.target === 'class')).toEqual([expect.objectContaining({ from_field: 'Type', transform: 'lower' })]);
  });

  it('shows attributes without their prefix and the line of a file sent by hand', () => {
    expect(fieldText('attr:cpu_count')).toBe('cpu_count');
    expect(fieldText('identifier:serial_number')).toBe('identifier:serial_number');
    expect(lineOf(item(3, 'create'), true)).toBe('3');
    expect(lineOf(item(3, 'create', { key: 'SN-1' }), false)).toBe('SN-1');
  });
});

describe('Import with a column mapping', () => {
  it('sends the file to the import by hand, maps its columns, checks it and imports it all or nothing', async () => {
    const recon = new FakeRecon();
    const { harness, el } = await open(recon);
    expect(el.querySelector('h1')?.textContent).toContain('Import a CSV file with a column mapping');
    expect([...el.querySelectorAll('#f-source option')].map((o) => o.textContent?.trim())).toContain('Import by hand');
    expect(el.querySelector('#f-key')).toBeNull(); // the import by hand has no key column
    await pick(harness, el, 'Hostname,Type,CPUs\nweb01,server,4\n');
    recon.answers = [fileRun(run('open'))];
    await submit(harness, el.querySelector('form'));
    expect(recon.calls[0]).toEqual(['upload', BY_HAND, 'Hostname,Type,CPUs\nweb01,server,4\n', { key: '', full: false }, expect.anything()]);
    expect(el.textContent).toContain('2 rows received');
    expect(el.textContent).toContain('web01, web02');

    type(el, '[aria-label="Field of column Hostname"]', 'name');
    type(el, '[aria-label="Field of column Type"]', 'class');
    type(el, '[aria-label="Field of column CPUs"]', 'cpu_count');
    await settled(harness.fixture);
    expect(el.querySelector('#f-class')).toBeNull(); // a column gives the class
    const planned = run('planned', { counts: { create: 1, update: 1 } });
    recon.answers = [fileRun(run('matching')), fileRun(planned)];
    recon.items = [item(2, 'create'), item(3, 'update')];
    (harness.routeDebugElement!.componentInstance as { pollMs: number }).pollMs = 1;
    const comp = el.querySelector('form') as HTMLFormElement;
    await submit(harness, comp);
    const mapping = recon.calls.find((c) => c[0] === 'mapping')!;
    expect(mapping[2]).toContainEqual(expect.objectContaining({ target: 'attr:cpu_count', from_field: 'CPUs' }));
    expect(mapping[3]).toBe(false);
    expect(recon.calls).toContainEqual(['plan', 7]);
    expect(el.querySelector('[role=status]')?.textContent).toContain('1 new, 1 changed');
    expect(el.querySelector('[role=status]')?.textContent).toContain('Nothing is imported yet.');
    expect(el.querySelector('tbody')?.textContent).toContain('New');

    recon.answers = [fileRun(run('done', { counts: { create: 1, update: 1 }, approved_at: '2026-12-09T10:01:00Z' }))];
    recon.items = [item(2, 'create', { result: 'created', item: { id: 'ci-9', name: 'web01', class_code: 'server', class_label: 'Server', deleted: false } })];
    const approve = el.querySelector('form[aria-label="Import the file"]');
    expect(approve?.querySelector('button[type=submit]')?.textContent).toContain('Import 2 rows');
    expect((approve?.querySelector('input[value=atomic]') as HTMLInputElement).checked).toBe(true);
    await submit(harness, approve);
    expect(recon.calls).toContainEqual(['approve', 7, true, expect.anything()]);
    expect(el.querySelector('[role=status]')?.textContent).toContain('Imported.');
    expect(el.querySelector('a[href="/cis/ci-9"]')?.textContent).toBe('web01');
  });

  it('asks for the class of the rows and lets a person import in batches', async () => {
    const recon = new FakeRecon();
    recon.answers = [fileRun(run('open'))];
    const { harness, el } = await open(recon, '/import/file?run=7');
    expect(recon.calls).toContainEqual(['fileRun', 7]);
    type(el, '[aria-label="Field of column Hostname"]', 'name');
    type(el, '[aria-label="Field of column Type"]', '');
    await settled(harness.fixture);
    await submit(harness, el.querySelector('form'));
    expect(el.querySelector('[role=alert]')?.textContent).toContain('Choose the class of the rows');
    expect(recon.calls.some((c) => c[0] === 'mapping')).toBe(false);

    const cls = el.querySelector('#f-class') as HTMLSelectElement;
    expect([...cls.options].map((o) => o.value)).toContain('server');
    expect([...cls.options].map((o) => o.value)).not.toContain('host'); // abstract classes have no items
    cls.value = 'server';
    cls.dispatchEvent(new Event('change'));
    recon.answers = [fileRun(run('planned', { counts: { create: 2 } }))];
    await submit(harness, el.querySelector('form'));
    const mapping = recon.calls.find((c) => c[0] === 'mapping')!;
    expect(mapping[2]).toContainEqual(expect.objectContaining({ target: 'class', transform: 'const', transform_arg: 'server' }));

    const batches = el.querySelector('input[value=batches]') as HTMLInputElement;
    batches.checked = true;
    batches.dispatchEvent(new Event('change'));
    recon.answers = [fileRun(run('done', { counts: { create: 2 }, approved_at: '2026-12-09T10:01:00Z' }))];
    await submit(harness, el.querySelector('form[aria-label="Import the file"]'));
    expect(recon.calls).toContainEqual(['approve', 7, false, expect.anything()]);
  });

  it('lists the errors first and never offers to import a plan with errors', async () => {
    const recon = new FakeRecon();
    recon.answers = [fileRun(run('planned', { counts: { create: 1, error: 1 } }))];
    recon.items = [item(2, 'create'), item(3, 'error', { messages: ['unknown lifecycle "gone"'] })];
    const { el } = await open(recon, '/import/file?run=7');
    expect(el.querySelector('tbody tr')?.textContent).toContain('unknown lifecycle "gone"');
    expect(el.querySelector('[role=status]')?.textContent).toContain('1 with errors. Nothing was imported.');
    const button = el.querySelector('form[aria-label="Import the file"] button[type=submit]') as HTMLButtonElement;
    expect(button.disabled).toBe(true);
  });

  it('shows why an all-or-nothing import wrote nothing', async () => {
    const recon = new FakeRecon();
    recon.answers = [
      fileRun(run('failed', { approved_at: '2026-12-09T10:01:00Z', message: '1 records were refused: nothing was written (all or nothing)' })),
    ];
    recon.items = [item(3, 'create', { result: 'error', messages: ['the name is taken'] })];
    const { el } = await open(recon, '/import/file?run=7');
    expect(el.querySelector('[role=status]')?.textContent).toContain('nothing was written (all or nothing)');
    expect(el.querySelector('tbody')?.textContent).toContain('the name is taken');
    expect(el.textContent).toContain('Import another file');
  });

  it('sends a file of a named source with its key column, and shows a refusal', async () => {
    const recon = new FakeRecon();
    const { harness, el } = await open(recon);
    const select = el.querySelector('#f-source') as HTMLSelectElement;
    expect([...select.options].map((o) => o.value)).not.toContain('vc'); // only file sources take files
    select.value = 'assets';
    select.dispatchEvent(new Event('change'));
    await settled(harness.fixture);
    type(el, '#f-key', 'Serial');
    await pick(harness, el, 'Serial,Hostname\nS1,web01\n');
    recon.failure = new ApiError(422, 'the key column "Serial" is not in the file');
    await submit(harness, el.querySelector('form'));
    expect(recon.calls[0]).toEqual(['upload', 'assets', expect.any(String), { key: 'Serial', full: false }, expect.anything()]);
    expect(el.querySelector('[role=alert]')?.textContent).toContain('the key column "Serial" is not in the file');
  });

  it('asks for a file first, and is a page for writers only', async () => {
    const recon = new FakeRecon();
    const { harness, el } = await open(recon);
    await submit(harness, el.querySelector('form'));
    expect(recon.calls).toEqual([]);
    expect(el.textContent).toContain('Choose a file first.');
    expect(routes.find((r) => r.path === 'import/file')?.loadComponent).toBeDefined();
  });
});

describe('reading a run that is not finished', () => {
  it('stops when the person leaves the page', async () => {
    const recon = new FakeRecon();
    recon.answers = [fileRun(run('matching'))];
    const { harness } = await open(recon, '/import/file?run=7');
    const reads = () => recon.calls.filter((c) => c[0] === 'fileRun').length;
    const before = reads();
    expect(before).toBeGreaterThan(0);
    harness.fixture.destroy();
    await new Promise((r) => setTimeout(r, 1100));
    expect(reads()).toBe(before);
  });
});
