import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter, withComponentInputBinding } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { CiClass, Me, ReconRule, ReconRuleIn, Source } from './api';
import { ApiError, ApiService, Change } from './api.service';
import { routes } from './app.routes';
import { Auth, WRITER_ROLES } from './auth';
import { ReconApi } from './recon-api';
import { settled } from './testing';
import { WinnerRules, fromWinnerDrafts, toWinnerDraft } from './winner-rules';

function source(code: string, label: string, kind: Source['kind'], priority: number): Source {
  return {
    id: priority + 1,
    code,
    label,
    kind,
    connector: null,
    priority,
    organization: null,
    subject: null,
    roles: [],
    enabled: true,
    on_missing: 'mark',
    missing_grace_runs: 2,
    stale_after_hours: null,
    stop_missing_pct: 10,
    stop_update_pct: null,
    stop_create_pct: null,
    stop_min_records_pct: 50,
    first_run_approved: true,
    row_version: 1,
    created_at: '2026-12-09T10:00:00Z',
    updated_at: '2026-12-09T10:00:00Z',
    last_run: null,
    config: null,
  };
}

const SOURCES: Source[] = [source('vc', 'vCenter DC1', 'push', 100), source('manual', 'Edits by hand', 'manual', 0)];
const CLASSES: CiClass[] = [
  { code: 'ci', label: 'Item', parent: null, is_abstract: true },
  { code: 'server', label: 'Server', parent: 'ci', is_abstract: false },
];
const RULE: ReconRule = {
  class_code: 'server',
  class_label: 'Server',
  attr: 'attr:cpu_count',
  attr_label: 'CPU count',
  source: 'manual',
  source_label: 'Edits by hand',
  priority: 200,
};

class FakeRecon {
  rules: ReconRule[] = [RULE];
  writes: [ReconRuleIn[], Change][] = [];
  writeError: ApiError | null = null;

  sources(): Promise<Source[]> {
    return Promise.resolve(SOURCES);
  }
  reconRules(): Promise<ReconRule[]> {
    return Promise.resolve(this.rules);
  }
  setReconRules(rules: ReconRuleIn[], change: Change): Promise<ReconRule[]> {
    this.writes.push([rules, change]);
    if (this.writeError) return Promise.reject(this.writeError);
    this.rules = rules.map((r) => ({
      ...r,
      class_label: r.class_code === 'ci' ? 'Item' : 'Server',
      attr_label: r.attr === '*' ? 'Every field' : r.attr,
      source_label: r.source === 'vc' ? 'vCenter DC1' : 'Edits by hand',
    }));
    return Promise.resolve(this.rules);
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
  const api = { classes: () => Promise.resolve(CLASSES) } as unknown as ApiService;
  TestBed.configureTestingModule({
    providers: [
      provideRouter(routes, withComponentInputBinding()),
      { provide: ApiService, useValue: api },
      { provide: ReconApi, useValue: recon },
      { provide: Auth, useValue: fakeAuth(roles) },
    ],
  });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl('/recon-rules', WinnerRules);
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

function input(el: HTMLElement, selector: string, value: string): void {
  const field = el.querySelector(selector) as HTMLInputElement | HTMLSelectElement;
  field.value = value;
  field.dispatchEvent(new Event(field instanceof HTMLSelectElement ? 'change' : 'input'));
}

function cells(el: HTMLElement, rows: string): string[][] {
  return [...el.querySelectorAll(rows)].map((r) => [...r.querySelectorAll('th, td')].map((c) => c.textContent?.trim() ?? ''));
}

function button(el: HTMLElement, text: string): HTMLButtonElement {
  const found = [...el.querySelectorAll('button')].find((b) => b.textContent?.trim().startsWith(text));
  if (!found) throw new Error(`no button ${text}`);
  return found as HTMLButtonElement;
}

describe('winner rule helpers', () => {
  it('turn rules into drafts and back', () => {
    const draft = toWinnerDraft(RULE);
    expect(draft).toEqual({ classCode: 'server', field: 'attr', attr: 'cpu_count', source: 'manual', priority: '200' });
    expect(fromWinnerDrafts([draft, { classCode: 'ci', field: '*', attr: '', source: 'vc', priority: ' 150 ' }])).toEqual([
      { class_code: 'server', attr: 'attr:cpu_count', source: 'manual', priority: 200 },
      { class_code: 'ci', attr: '*', source: 'vc', priority: 150 },
    ]);
  });

  it('say the first problem of a draft', () => {
    const ok = toWinnerDraft(RULE);
    expect(fromWinnerDrafts([{ ...ok, classCode: '' }])).toBe('Rule 1: choose a class.');
    expect(fromWinnerDrafts([ok, { ...ok, source: '' }])).toBe('Rule 2: choose a source.');
    expect(fromWinnerDrafts([{ ...ok, attr: 'CPU count' }])).toContain('code of the attribute');
    expect(fromWinnerDrafts([{ ...ok, priority: '-1' }])).toContain('from 0 to 1000');
    expect(fromWinnerDrafts([{ ...ok, priority: '' }])).toContain('from 0 to 1000');
    expect(fromWinnerDrafts([])).toEqual([]);
  });
});

describe('Which source wins page', () => {
  it('is loaded on first use', () => {
    const route = routes.find((r) => r.path === 'recon-rules');
    expect(route?.loadComponent).toBeDefined();
    expect(route?.component).toBeUndefined();
  });

  it('shows the priority of each source and the rules, without a form for other users', async () => {
    const { el } = await open(new FakeRecon(), ['product-owner']);
    expect(el.querySelector('h1')?.textContent).toBe('Which source wins');
    expect(cells(el, '#source-priorities tbody tr')).toEqual([
      ['Edits by hand', '0'],
      ['vCenter DC1', '100'],
    ]);
    expect(cells(el, '#winner-rules tbody tr')).toEqual([['Server', 'CPU count', 'Edits by hand', '200']]);
    expect(el.querySelector('form')).toBeNull();
  });

  it('says when there is no rule', async () => {
    const recon = new FakeRecon();
    recon.rules = [];
    const { el } = await open(recon);
    expect(el.textContent).toContain('No rules: the priority of each source holds for every field.');
  });

  it('lets an administrator add a rule and save every rule', async () => {
    const recon = new FakeRecon();
    const { harness, el } = await open(recon, ['admin']);
    expect((el.querySelector('#wr-attr-0') as HTMLInputElement).value).toBe('cpu_count');
    button(el, 'Add a rule').click();
    await settled(harness.fixture);
    input(el, '#wr-class-1', 'ci');
    input(el, '#wr-source-1', 'vc');
    input(el, '#wr-priority-1', '150');
    input(el, '#wr-reason', 'vCenter knows the hardware');
    await settled(harness.fixture);
    button(el, 'Save the rules').click();
    await settled(harness.fixture);
    expect(recon.writes[0][0]).toEqual([
      { class_code: 'server', attr: 'attr:cpu_count', source: 'manual', priority: 200 },
      { class_code: 'ci', attr: '*', source: 'vc', priority: 150 },
    ]);
    expect(recon.writes[0][1].reason).toBe('vCenter knows the hardware');
    expect(el.querySelector('[role=status]')?.textContent).toContain('The rules are saved.');
    expect(el.querySelectorAll('#winner-rules tbody tr').length).toBe(2);
  });

  it('says what is wrong before saving, and the answer of the server', async () => {
    const recon = new FakeRecon();
    const { harness, el } = await open(recon, ['admin']);
    button(el, 'Add a rule').click();
    await settled(harness.fixture);
    button(el, 'Save the rules').click();
    await settled(harness.fixture);
    expect(el.querySelector('[role=alert]')?.textContent).toContain('Rule 2: choose a class.');
    expect(recon.writes.length).toBe(0);
    button(el, 'Remove rule 2').click();
    recon.writeError = new ApiError(422, 'class server and its subclasses have no attribute "cpu"');
    await settled(harness.fixture);
    button(el, 'Save the rules').click();
    await settled(harness.fixture);
    expect(el.querySelector('[role=alert]')?.textContent).toContain('no attribute');
  });
});
