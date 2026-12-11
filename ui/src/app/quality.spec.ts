import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import {
  FilterField,
  Metamodel,
  QualityFindingPage,
  QualityRule,
  QualityRuleIn,
  QualityRuleList,
  QualityRulePatch,
  QualityRunQueued,
  QualitySummary,
  QueryCheck,
  SearchPage,
  SearchQuery,
} from './api';
import { client } from './api/client.gen';
import { ApiError, Change } from './api.service';
import { Auth } from './auth';
import { CiQualityPanel } from './ci-quality';
import { QualityApi, QualityExportOptions } from './quality-api';
import { codeOf, countsSentence, errorsQuery, percentText, problemText, sparkPath, trendText, wouldBeText } from './quality-rule';
import { ExportedFile, SearchApi } from './search-api';
import { FakeApi, providers, settled } from './testing';

function rule(code: string, more: Partial<QualityRule> = {}): QualityRule {
  return {
    code,
    name: code.replaceAll('-', ' '),
    description: 'Add the owner of the application.',
    category: 'ownership',
    scope: { v: 1, class: 'application', where: { field: 'lifecycle', op: 'eq', value: 'active' } },
    test: { contact: 'owner' },
    test_finds: 'valid',
    severity: 'medium',
    enabled: true,
    state: 'ok',
    problem: null,
    checked: 40,
    errors: 3,
    percent: 7.5,
    row_version: 2,
    created_at: '2026-12-01T10:00:00Z',
    updated_at: '2026-12-10T10:00:00Z',
    updated_by: 'ada',
    ...more,
  };
}

class FakeQuality implements Partial<QualityApi> {
  rulesList: QualityRule[] = [
    rule('application-without-owner', { name: 'Active application with no owner' }),
    rule('server-without-location', { name: 'Active server with no location', category: 'location', checked: 10, errors: 0, percent: 0 }),
    rule('gone-attribute', { name: 'Uses a gone attribute', category: 'location', state: 'broken', problem: 'the test: where.field: there is no field attr:gone', checked: 0, errors: 0, percent: null }),
  ];
  calls: unknown[][] = [];
  itemsAnswer: QualityFindingPage | ApiError = {
    code: 'application-without-owner',
    name: 'Active application with no owner',
    total: 51,
    limit: 50,
    offset: 0,
    items: [
      {
        id: 'c-1',
        name: 'alpha-app',
        class: 'application',
        class_label: 'Application',
        lifecycle: 'active',
        organization: { id: 'o-retail', name: 'Retail' },
        since: '2026-12-01T02:30:00Z',
      },
    ],
  };
  writeError: ApiError | null = null;

  rules(organization: string | null): Promise<QualityRuleList> {
    this.calls.push(['rules', organization]);
    return Promise.resolve({ day: '2026-12-11', items: this.rulesList });
  }
  summary(organization: string | null, days: number): Promise<QualitySummary> {
    this.calls.push(['summary', organization, days]);
    return Promise.resolve({
      day: '2026-12-11',
      last_run: { id: 4, state: 'done', started_at: '2026-12-11T02:30:00Z', finished_at: '2026-12-11T02:31:00Z', rules: 3, broken: 1 },
      checked: 50,
      errors: 3,
      rules: this.rulesList.map((r) => ({
        code: r.code,
        name: r.name,
        category: r.category,
        severity: r.severity,
        enabled: r.enabled,
        state: r.state,
        checked: r.checked,
        errors: r.errors,
        percent: r.percent,
        trend: [
          { day: '2026-12-10', checked: 40, errors: 5 },
          { day: '2026-12-11', checked: 40, errors: r.errors ?? 0 },
        ],
      })),
      organizations: [{ id: 'o-retail', name: 'Retail', checked: 50, errors: 3, percent: 6 }],
      trend: [],
    });
  }
  rule(code: string, organization: string | null = null): Promise<QualityRule> {
    this.calls.push(['rule', code, organization]);
    const found = this.rulesList.find((r) => r.code === code);
    return found ? Promise.resolve(found) : Promise.reject(new ApiError(404, 'data quality rule not found'));
  }
  items(code: string, organization: string | null, limit: number, offset: number): Promise<QualityFindingPage> {
    this.calls.push(['items', code, organization, limit, offset]);
    return this.itemsAnswer instanceof ApiError ? Promise.reject(this.itemsAnswer) : Promise.resolve(this.itemsAnswer);
  }
  create(body: QualityRuleIn, change: Change): Promise<QualityRule> {
    this.calls.push(['create', body, change]);
    return this.writeError ? Promise.reject(this.writeError) : Promise.resolve(rule(body.code));
  }
  update(code: string, body: QualityRulePatch, change: Change): Promise<QualityRule> {
    this.calls.push(['update', code, body, change]);
    return this.writeError ? Promise.reject(this.writeError) : Promise.resolve(rule(code));
  }
  runNow(change: Change): Promise<QualityRunQueued> {
    this.calls.push(['run', change]);
    return Promise.resolve({ job_id: 7, queued_already: false });
  }
  exportFile(code: string, options: QualityExportOptions): Promise<ExportedFile> {
    this.calls.push(['export', code, options]);
    return Promise.resolve({ blob: new Blob(['x']), name: `cairn-quality-${code}-2026-12-11.csv` });
  }
}

const FIELDS: FilterField[] = [
  { field: 'name', label: 'Name', kind: 'text', data_type: null, operators: ['eq', 'contains', 'is_set'], values: null, sortable: true },
  {
    field: 'lifecycle',
    label: 'Lifecycle',
    kind: 'choice',
    data_type: null,
    operators: ['eq', 'ne', 'in', 'is_set'],
    values: [
      { code: 'planned', label: 'Planned' },
      { code: 'active', label: 'Active' },
    ],
    sortable: true,
  },
];

const MODEL: Metamodel = { version: 1, classes: [], rel_types: [], rel_rules: [] };

class FakeSearch implements Partial<SearchApi> {
  searches: SearchQuery[] = [];
  checks: SearchQuery[] = [];
  result: QueryCheck = { valid: true, errors: [] };

  search(query: SearchQuery): Promise<SearchPage> {
    this.searches.push(query);
    const total = query.where && 'and' in query.where && query.where.and.length > 1 ? 12 : 340;
    return Promise.resolve({ total, limit: 1, offset: 0, columns: ['name'], items: [] });
  }
  check(query: SearchQuery): Promise<QueryCheck> {
    this.checks.push(query);
    return Promise.resolve(this.result);
  }
  fields(): Promise<FilterField[]> {
    return Promise.resolve(FIELDS);
  }
  metamodel(): Promise<Metamodel> {
    return Promise.resolve(MODEL);
  }
}

class Api extends FakeApi {
  organizationTree() {
    return Promise.resolve([]);
  }
}

async function open(url: string, fake = new FakeQuality(), search = new FakeSearch(), roles: string[] | null = null) {
  TestBed.configureTestingModule({
    providers: [...providers(new Api()), { provide: QualityApi, useValue: fake }, { provide: SearchApi, useValue: search }],
  });
  if (roles) {
    const auth = TestBed.inject(Auth);
    auth.mode.set('oidc');
    auth.user.set({ auth_mode: 'oidc', subject: 's', preferred_username: 'rita', name: 'Rita', roles });
  }
  const harness = await RouterTestingHarness.create(url);
  await settled(harness.fixture);
  return { harness, fake, search, el: harness.routeNativeElement as HTMLElement };
}

function button(el: HTMLElement, text: string): HTMLButtonElement {
  const found = [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === text);
  if (!found) {
    throw new Error(`no button ${text}`);
  }
  return found;
}

function text(el: Element | null): string {
  return el?.textContent?.replace(/\s+/g, ' ').trim() ?? '';
}

describe('data quality words and queries', () => {
  it('builds the query of the items in error as the server does', () => {
    const scope: SearchQuery = { v: 1, class: 'server', where: { field: 'lifecycle', op: 'eq', value: 'active' }, columns: ['name'], sort: [{ field: 'name' }] };
    expect(errorsQuery(scope, { contact: 'owner' }, 'valid')).toEqual({
      v: 1,
      class: 'server',
      where: { and: [{ field: 'lifecycle', op: 'eq', value: 'active' }, { not: { contact: 'owner' } }] },
    });
    expect(errorsQuery({ v: 1 }, { contact: 'owner' }, 'errors')).toEqual({ v: 1, where: { and: [{ contact: 'owner' }] } });
  });

  it('says why a rule cannot run in plain words, without the places of the engine', () => {
    expect(problemText('the test: where.field: there is no field attr:gone')).toBe('The test: there is no field attr:gone.');
    expect(problemText('the scope: where.and[1].value: the value must be a number')).toBe('The scope: the value must be a number.');
    expect(problemText(null)).toBe('The rule cannot run.');
  });

  it('writes counts, percents, trends and codes for people', () => {
    expect(countsSentence(340, 12)).toBe('12 of 340 items checked are wrong.');
    expect(countsSentence(null, null)).toBe('The rule has not run yet.');
    expect(countsSentence(0, 0)).toBe('The rule checked no item.');
    expect(wouldBeText(1, 1)).toBe('1 of 1 item would be errors.');
    expect(percentText(7.5)).toBe('7.5 %');
    expect(percentText(null)).toBe('—');
    expect(trendText([])).toBe('No run in the last 30 days.');
    expect(trendText([{ day: '2026-12-10', checked: 4, errors: 4 }, { day: '2026-12-11', checked: 4, errors: 2 }])).toBe(
      'Errors from 2026-12-10 to 2026-12-11: from 4 to 2.',
    );
    expect(sparkPath([{ errors: 4 }, { errors: 0 }])).toBe('M0,2 L100,18');
    expect(sparkPath([])).toBe('');
    expect(codeOf('  Server with no Owner (été) ')).toBe('server-with-no-owner-ete');
  });
});

describe('Data quality page', () => {
  afterEach(() => vi.restoreAllMocks());

  it('lists the rules by category with their counts, a trend, the broken one in words, and the organizations', async () => {
    const { el, fake } = await open('/quality');
    expect(text(el.querySelector('h1'))).toBe('Data quality');
    const groups = [...el.querySelectorAll('#quality-rules th[scope="colgroup"]')].map((t) => text(t));
    expect(groups).toEqual(['Ownership', 'Location']);
    const rows = [...el.querySelectorAll('#quality-rules tbody tr')].map((r) => text(r));
    const cells = [...el.querySelectorAll('#quality-rules tbody tr')].map((r) => [...r.children].map((c) => text(c)));
    expect(cells).toContainEqual(['Active application with no owner', '40', '3', '7.5 %', '']);
    expect(rows.find((r) => r.startsWith('Uses a gone attribute'))).toContain('Cannot run: The test: there is no field attr:gone.');
    expect(el.querySelector('#quality-rules svg')?.getAttribute('aria-label')).toBe('Errors from 2026-12-10 to 2026-12-11: from 5 to 3.');
    expect(el.querySelector('#quality-rules a')?.getAttribute('href')).toBe('/quality/rules/application-without-owner');
    expect([...el.querySelectorAll('#quality-organizations tbody tr > *')].map((c) => text(c))).toEqual(['Retail', '50', '3', '6 %']);
    expect(text(el.querySelector('#quality-last-run'))).toContain('3 rules, 1 broken');
    expect(fake.calls).toContainEqual(['summary', null, 30]);
    // Sign-in off: everything is allowed, so "New rule" and "Run now" show.
    button(el, 'Run the rules now').click();
    await new Promise((r) => setTimeout(r));
    expect(fake.calls.some((c) => c[0] === 'run')).toBe(true);
  });

  it('reads the counts of the organization of its address, and hides the actions of administrators', async () => {
    const id = '019aaaaa-0000-7000-8000-0000000000aa';
    const { el, fake } = await open(`/quality?organization=${id}`, new FakeQuality(), new FakeSearch(), ['rssi']);
    expect(fake.calls).toContainEqual(['rules', id]);
    expect(fake.calls).toContainEqual(['summary', id, 30]);
    expect(el.querySelector('a[href="/quality/rules/new"]')).toBeNull();
    expect([...el.querySelectorAll('button')].some((b) => b.textContent?.includes('Run'))).toBe(false);
    expect(el.querySelector('#quality-rules a')?.getAttribute('href')).toBe(`/quality/rules/application-without-owner?organization=${id}`);
  });
});

describe('page of a data quality rule', () => {
  afterEach(() => vi.restoreAllMocks());

  it('shows what the rule checks, how to fix, the items in error with paging, and exports them', async () => {
    const { el, fake } = await open('/quality/rules/application-without-owner');
    expect(text(el.querySelector('h1'))).toBe('Active application with no owner');
    expect(text(el.querySelector('#rule-description'))).toBe('Add the owner of the application.');
    expect(text(el.querySelector('#rule-scope'))).toBe('Items of the class Application where Lifecycle is Active.');
    expect(text(el.querySelector('#rule-test'))).toBe('The item does not match: someone has the role Owner.');
    expect(text(el.querySelector('#rule-counts'))).toBe('3 of 40 items checked are wrong.');
    const cells = [...el.querySelectorAll('#rule-items tbody tr')].map((r) => [...r.children].map((c) => text(c)));
    expect(cells).toEqual([['alpha-app', 'Application', 'Retail', '2026-12-01']]);
    expect(el.querySelector('#rule-items a')?.getAttribute('href')).toBe('/cis/c-1');
    expect(el.querySelector('a[rel="next"]')?.getAttribute('href')).toBe('/quality/rules/application-without-owner?offset=50');
    expect(fake.calls.filter((c) => c[0] === 'items')).toEqual([['items', 'application-without-owner', null, 50, 0]]);
    vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:x');
    vi.spyOn(URL, 'revokeObjectURL').mockReturnValue(undefined);
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockReturnValue(undefined);
    button(el, 'Download').click();
    await new Promise((r) => setTimeout(r));
    expect(fake.calls).toContainEqual(['export', 'application-without-owner', { format: 'csv' }]);
    expect(el.querySelector('a[href="/quality/rules/application-without-owner/edit"]')).not.toBeNull();
  });

  it('says in words why a broken rule cannot run', async () => {
    const { el } = await open('/quality/rules/gone-attribute', new FakeQuality(), new FakeSearch(), ['rssi']);
    expect(text(el.querySelector('#rule-problem'))).toBe('This rule cannot run: The test: there is no field attr:gone. The list below is from an earlier run.');
    expect(el.querySelector('a[href="/quality/rules/gone-attribute/edit"]')).toBeNull();
  });

  it('says when the rule is not found', async () => {
    const { el } = await open('/quality/rules/nope');
    expect(text(el.querySelector('[role="alert"]'))).toBe('The data quality rule was not found.');
  });
});

describe('editor of a data quality rule', () => {
  afterEach(() => vi.restoreAllMocks());

  it('reads the rule into the condition builders, counts the items that would be errors, and saves what changed', async () => {
    const { el, fake, search, harness } = await open('/quality/rules/application-without-owner/edit');
    expect((el.querySelector('#q-name') as HTMLInputElement).value).toBe('Active application with no owner');
    expect((el.querySelector('#qs-class') as HTMLSelectElement).value).toBe('application');
    const legends = [...el.querySelectorAll('legend')].map((l) => text(l));
    expect(legends).toEqual(expect.arrayContaining(['Items checked', 'Conditions on the items checked', 'Condition 1', 'Wrong when', 'Contact 1']));
    expect(text(el.querySelector('#q-test-words'))).toBe('An item is wrong when it does not match: someone has the role Owner.');
    // Every control has a label.
    for (const control of el.querySelectorAll('input:not([type="radio"]):not([type="checkbox"]), select, textarea')) {
      const id = control.getAttribute('id');
      expect(id && el.querySelector(`label[for="${id}"]`), `label of ${id}`).toBeTruthy();
    }
    await new Promise((r) => setTimeout(r, 700));
    await settled(harness.fixture);
    expect(text(el.querySelector('#q-count'))).toBe('12 of 340 items would be errors. Among the items you can see, now.');
    expect(search.searches).toContainEqual({
      v: 1,
      class: 'application',
      where: { and: [{ field: 'lifecycle', op: 'eq', value: 'active' }, { not: { contact: 'owner' } }] },
    });

    (el.querySelector('input[name="q-finds"][value="errors"]') as HTMLInputElement).click();
    await settled(harness.fixture);
    expect(text(el.querySelector('#q-test-words'))).toBe('An item is wrong when it matches: someone has the role Owner.');
    button(el, 'Save').click();
    await settled(harness.fixture);
    const update = fake.calls.find((c) => c[0] === 'update');
    expect(update?.[1]).toBe('application-without-owner');
    // The scope and the test did not change: they are not sent (a changed one would drop the errors found).
    expect(update?.[2]).toEqual({
      name: 'Active application with no owner',
      description: 'Add the owner of the application.',
      category: 'ownership',
      severity: 'medium',
      enabled: true,
      row_version: 2,
      test_finds: 'errors',
    });
    expect(harness.routeNativeElement?.querySelector('h1')?.textContent?.trim()).toBe('Active application with no owner');
  });

  it('creates a rule with a test built in the builder, and puts the messages of the engine on the conditions', async () => {
    const { el, fake, search, harness } = await open('/quality/rules/new');
    const name = el.querySelector('#q-name') as HTMLInputElement;
    name.value = 'Server with no name';
    name.dispatchEvent(new Event('input'));
    await settled(harness.fixture);
    expect((el.querySelector('#q-code') as HTMLInputElement).value).toBe('server-with-no-name');
    button(el, 'Save').click();
    await settled(harness.fixture);
    expect(text(el.querySelector('[role="alert"]'))).toBe('Add at least one condition to the test.');
    // Add a condition to the test: the second "Add a condition" button is the one of the test.
    const adds = [...el.querySelectorAll('button')].filter((b) => b.textContent?.trim() === 'Add a condition');
    adds[1].click();
    await settled(harness.fixture);
    const field = el.querySelector('select[id^="qt-"][id$="-first"]') as HTMLSelectElement;
    field.value = 'name';
    field.dispatchEvent(new Event('change'));
    await settled(harness.fixture);
    const op = el.querySelector('select[id^="qt-"][id$="-op"]') as HTMLSelectElement;
    op.value = 'is_set';
    op.dispatchEvent(new Event('change'));
    await settled(harness.fixture);
    search.result = { valid: false, errors: ['where.op: this test does not fit'] };
    button(el, 'Save').click();
    await settled(harness.fixture);
    expect(text(el.querySelector('.field-error[id^="qt-"]'))).toBe('This test does not fit.');
    expect(fake.calls.some((c) => c[0] === 'create')).toBe(false);
    search.result = { valid: true, errors: [] };
    button(el, 'Save').click();
    await settled(harness.fixture);
    const create = fake.calls.find((c) => c[0] === 'create');
    expect(create?.[1]).toMatchObject({ code: 'server-with-no-name', name: 'Server with no name', category: 'other', scope: { v: 1 }, test: { field: 'name', op: 'is_set' }, test_finds: 'valid' });
  });

  it('sends a user who is not an administrator to the Data quality page', async () => {
    const { harness } = await open('/quality/rules/new', new FakeQuality(), new FakeSearch(), ['rssi']);
    expect(text(harness.routeNativeElement?.querySelector('h1') ?? null)).toBe('Data quality');
  });
});

describe('Data quality section of the item page', () => {
  beforeEach(() => client.setConfig({ baseUrl: 'http://cairn.test' }));
  afterEach(() => {
    client.setConfig({ baseUrl: '' });
    vi.restoreAllMocks();
  });

  function reply(body: unknown, status = 200): Response {
    return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
  }

  it('lists the rules the item breaks, with since when and how to fix', async () => {
    const fetch = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      reply({
        ci_id: 'c-1',
        items: [{ code: 'application-without-owner', name: 'Active application with no owner', description: 'Add the owner.', category: 'ownership', severity: 'medium', state: 'ok', since: '2026-12-01T02:30:00Z' }],
      }),
    );
    TestBed.configureTestingModule({ providers: providers(new FakeApi()) });
    const fixture = TestBed.createComponent(CiQualityPanel);
    fixture.componentRef.setInput('ciId', 'c-1');
    await settled(fixture);
    await new Promise((r) => setTimeout(r));
    await settled(fixture);
    expect(new URL((fetch.mock.calls[0][0] as Request).url).pathname).toBe('/cis/c-1/quality');
    const el = fixture.nativeElement as HTMLElement;
    expect(text(el.querySelector('h2'))).toBe('Data quality');
    expect([...el.querySelectorAll('#ci-quality tbody td, #ci-quality tbody th')].map((c) => text(c))).toEqual([
      'Active application with no owner',
      '2026-12-01',
      'Add the owner.',
    ]);
    expect(el.querySelector('#ci-quality a')?.getAttribute('href')).toBe('/quality/rules/application-without-owner');
  });

  it('shows nothing when the item breaks no rule', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(reply({ ci_id: 'c-1', items: [] }));
    TestBed.configureTestingModule({ providers: providers(new FakeApi()) });
    const fixture = TestBed.createComponent(CiQualityPanel);
    fixture.componentRef.setInput('ciId', 'c-1');
    await settled(fixture);
    await new Promise((r) => setTimeout(r));
    await settled(fixture);
    expect((fixture.nativeElement as HTMLElement).textContent?.trim()).toBe('');
  });
});
