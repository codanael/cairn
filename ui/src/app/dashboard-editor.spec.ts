import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { Dashboard, DashboardIn, DashboardList, DashboardPatch, DashboardPreview, FilterField, Metamodel, QualityRuleList, SavedQuery, SavedQueryList, WidgetIn } from './api';
import { ApiError } from './api.service';
import { draftOf, draftProblem, groupFields, isDateField, newDraft, widgetMessage, widgetOf } from './dashboard-widgets';
import { DashboardsApi } from './dashboards-api';
import { QualityApi } from './quality-api';
import { SavedQueriesApi } from './saved-queries-api';
import { SearchApi } from './search-api';
import { FakeApi, providers, settled } from './testing';

const FIELDS: FilterField[] = [
  { field: 'name', label: 'Name', kind: 'text', data_type: null, operators: ['eq'], values: null, sortable: true },
  { field: 'class', label: 'Class', kind: 'class', data_type: null, operators: ['eq'], values: null, sortable: true },
  { field: 'organization', label: 'Organization', kind: 'org', data_type: null, operators: ['eq'], values: null, sortable: true },
  { field: 'lifecycle', label: 'Lifecycle', kind: 'list', data_type: null, operators: ['eq'], values: [{ code: 'active', label: 'Active' }], sortable: true },
  { field: 'created_at', label: 'Created', kind: 'timestamp', data_type: null, operators: ['gt'], values: null, sortable: true },
  { field: 'product_model', label: 'Product model', kind: 'ref', data_type: null, operators: ['eq'], values: null, sortable: true },
  { field: 'attr:runs_on', label: 'Runs on', kind: 'ref', data_type: 'ci_ref', operators: ['eq'], values: null, sortable: false },
  { field: 'attr:on_call', label: 'On call', kind: 'bool', data_type: 'bool', operators: ['eq'], values: null, sortable: true },
];

const MODEL: Metamodel = { version: 1, classes: [], rel_types: [], rel_rules: [] };

class FakeSearch implements Partial<SearchApi> {
  fields(): Promise<FilterField[]> {
    return Promise.resolve(FIELDS);
  }
  metamodel(): Promise<Metamodel> {
    return Promise.resolve(MODEL);
  }
}

class FakeSaved implements Partial<SavedQueriesApi> {
  list(): Promise<SavedQueryList> {
    const linux = { code: 'linux', name: 'Linux servers', class: 'server' } as SavedQuery;
    return Promise.resolve({ total: 1, limit: 200, offset: 0, items: [linux] });
  }
}

class FakeQuality implements Partial<QualityApi> {
  rules(): Promise<QualityRuleList> {
    return Promise.resolve({ day: null, items: [{ category: 'ownership' }, { category: 'location' }] } as QualityRuleList);
  }
}

class Api extends FakeApi {
  organizationTree() {
    return Promise.resolve([]);
  }
}

function dashboard(more: Partial<Dashboard> = {}): Dashboard {
  return {
    code: 'mine',
    name: 'Mine',
    description: null,
    owner_name: 'rita',
    mine: true,
    may_change: true,
    visibility: 'private',
    organization: null,
    favourite: false,
    widget_count: 2,
    row_version: 3,
    created_at: '2026-12-11T10:00:00Z',
    updated_at: '2026-12-11T10:00:00Z',
    updated_by: 'rita',
    widgets: [
      { position: 0, title: 'Servers', kind: 'count', definition: { title: 'Servers', kind: 'count', query: { v: 1, class: 'server' } }, needs_fix: false, problem: null },
      {
        position: 1,
        title: 'Gone',
        kind: 'groups',
        definition: { title: 'Gone', kind: 'groups', saved_query: 'linux', group_by: 'attr:gone', top: 5 },
        needs_fix: true,
        problem: 'group_by: there is no attribute gone',
      },
    ],
    ...more,
  };
}

class FakeDashboards implements Partial<DashboardsApi> {
  calls: unknown[][] = [];
  answer: Dashboard = dashboard();
  refuse: ApiError | null = null;
  get(code: string): Promise<Dashboard> {
    this.calls.push(['get', code]);
    return Promise.resolve(this.answer);
  }
  create(body: DashboardIn): Promise<Dashboard> {
    this.calls.push(['create', body]);
    return this.refuse ? Promise.reject(this.refuse) : Promise.resolve(dashboard({ code: 'new-one' }));
  }
  update(code: string, body: DashboardPatch): Promise<Dashboard> {
    this.calls.push(['update', code, body]);
    return Promise.resolve(dashboard());
  }
  remove(code: string): Promise<void> {
    this.calls.push(['remove', code]);
    return Promise.resolve();
  }
  preview(widgets: WidgetIn[]): Promise<DashboardPreview> {
    this.calls.push(['preview', widgets]);
    return Promise.resolve({
      widgets: widgets.map((w, i) => ({ position: i, title: w.title, kind: w.kind, definition: w, needs_fix: false, problem: null, data: { total: 7 } })),
    });
  }
  data(): Promise<never> {
    return new Promise(() => undefined);
  }
  list(): Promise<DashboardList> {
    return Promise.resolve({ total: 0, limit: 200, offset: 0, items: [] });
  }
}

async function open(url: string, fake = new FakeDashboards()) {
  TestBed.configureTestingModule({
    providers: [
      ...providers(new Api()),
      { provide: DashboardsApi, useValue: fake },
      { provide: SavedQueriesApi, useValue: new FakeSaved() },
      { provide: QualityApi, useValue: new FakeQuality() },
      { provide: SearchApi, useValue: new FakeSearch() },
    ],
  });
  const harness = await RouterTestingHarness.create(url);
  await settled(harness.fixture);
  return { harness, fake, el: harness.routeNativeElement as HTMLElement };
}

function button(el: HTMLElement, name: string): HTMLButtonElement {
  const found = [...el.querySelectorAll('button')].find((b) => (b.getAttribute('aria-label') ?? b.textContent?.trim()) === name);
  if (!found) {
    throw new Error(`no button ${name}`);
  }
  return found;
}

function type(el: HTMLElement, selector: string, value: string, event = 'input'): void {
  const box = el.querySelector(selector) as HTMLInputElement | HTMLSelectElement;
  box.value = value;
  box.dispatchEvent(new Event(event));
}

function rows(el: HTMLElement): string[] {
  return [...el.querySelectorAll('ol.widgets > li .name')].map((n) => n.textContent?.trim() ?? '');
}

describe('the widgets of the dashboard editor', () => {
  it('reads a stored widget and gives back only the keys of its kind', () => {
    const stored = { title: 'By class', kind: 'groups', query: { v: 1, class: 'server', columns: ['name'] }, group_by: 'class', top: 5, chart: 'bars' };
    const d = draftOf(stored);
    expect(widgetOf(d)).toEqual({ title: 'By class', kind: 'groups', query: { v: 1, class: 'server' }, group_by: 'class', top: 5 });
    d.kind = 'list';
    d.rows = 3;
    expect(widgetOf(d)).toEqual({ title: 'By class', kind: 'list', query: { v: 1, class: 'server', columns: ['name'] }, rows: 3 });
    d.kind = 'quality';
    expect(widgetOf(d)).toEqual({ title: 'By class', kind: 'quality' });
    const saved = draftOf({ title: ' Linux ', kind: 'count', saved_query: 'linux' });
    expect(widgetOf(saved)).toEqual({ title: 'Linux', kind: 'count', saved_query: 'linux' });
    expect(draftOf('not an object').kind).toBe('count');
    expect(draftOf({ kind: 'pie', top: 'x' }).top).toBeNull();
  });

  it('says what is not complete, and which fields make groups', () => {
    const d = newDraft();
    expect(draftProblem(d)).toBe('Give the widget a title.');
    d.title = 'Apps';
    expect(draftProblem(d)).toBeNull();
    d.source = 'saved';
    expect(draftProblem(d)).toBe('Choose a saved search.');
    d.savedQuery = 'linux';
    d.kind = 'groups';
    expect(draftProblem(d)).toBe('Choose the field of the groups.');
    d.groupBy = 'class';
    d.top = 21;
    expect(draftProblem(d)).toBe('Give a whole number from 1 to 20.');
    d.top = 20;
    expect(draftProblem(d)).toBeNull();
    expect(groupFields(FIELDS).map((f) => f.field)).toEqual(['class', 'organization', 'lifecycle', 'created_at', 'product_model', 'attr:on_call']);
    expect(isDateField(FIELDS, 'created_at')).toBe(true);
    expect(isDateField(FIELDS, 'class')).toBe(false);
    expect(widgetMessage('the dashboard is not valid: widgets[1]: name cannot be a group')).toBe('Widget 2: name cannot be a group.');
  });
});

describe('the dashboard editor', () => {
  it('makes a dashboard: adds widgets, moves and removes one, shows the numbers, then saves', async () => {
    const { el, fake, harness } = await open('/dashboards/new');
    expect(el.querySelector('h1')?.textContent).toBe('New dashboard');
    type(el, '#d-name', 'Servers');

    button(el, 'Add a widget').click();
    await settled(harness.fixture);
    type(el, '#w-title', 'All servers');
    type(el, '#w-class', 'server', 'change');
    await settled(harness.fixture);
    button(el, 'Done').click();
    await settled(harness.fixture);

    button(el, 'Add a widget').click();
    await settled(harness.fixture);
    type(el, '#w-title', 'By organization');
    type(el, '#w-kind', 'groups', 'change');
    await settled(harness.fixture);
    // The groups are of the class of the saved search: its fields.
    (el.querySelector('input[name="w-source"][value="saved"]') as HTMLInputElement).click();
    await settled(harness.fixture);
    type(el, '#w-saved', 'linux', 'change');
    await settled(harness.fixture);
    const options = [...el.querySelectorAll('#w-group option')].map((o) => o.textContent?.trim());
    expect(options).toEqual(['Choose a field', 'Class', 'Organization', 'Lifecycle', 'Created', 'Product model', 'On call']);
    type(el, '#w-group', 'organization', 'change');
    type(el, '#w-top', '5');
    await settled(harness.fixture);
    expect(el.querySelector('#w-chart')).toBeNull();

    button(el, 'Add a widget').click();
    await settled(harness.fixture);
    type(el, '#w-title', 'Errors');
    type(el, '#w-kind', 'quality', 'change');
    await settled(harness.fixture);
    expect([...el.querySelectorAll('#w-category option')].map((o) => o.textContent?.trim())).toEqual([
      'Every rule that is on',
      'Category location',
      'Category ownership',
    ]);
    button(el, 'Done').click();
    await settled(harness.fixture);
    expect(rows(el)).toEqual(['All servers', 'By organization', 'Errors']);

    button(el, 'Move up widget 2').click();
    await settled(harness.fixture);
    expect(rows(el)).toEqual(['By organization', 'All servers', 'Errors']);
    expect(button(el, 'Move up widget 1').disabled).toBe(true);
    button(el, 'Remove widget 3').click();
    await settled(harness.fixture);
    expect(rows(el)).toEqual(['By organization', 'All servers']);

    button(el, 'Show the numbers').click();
    await settled(harness.fixture);
    const sent = fake.calls.find((c) => c[0] === 'preview')?.[1];
    expect(sent).toEqual([
      { title: 'By organization', kind: 'groups', saved_query: 'linux', group_by: 'organization', top: 5 },
      { title: 'All servers', kind: 'count', query: { v: 1, class: 'server' } },
    ]);
    expect(el.querySelector('#preview')?.textContent).toBe('The numbers now');
    expect([...el.querySelectorAll('section h3')].map((h) => h.textContent)).toEqual(['By organization', 'All servers']);

    const router = TestBed.inject(Router);
    const go = vi.spyOn(router, 'navigate').mockResolvedValue(true);
    (el.querySelector('form') as HTMLFormElement).dispatchEvent(new Event('submit'));
    await settled(harness.fixture);
    const created = fake.calls.find((c) => c[0] === 'create')?.[1] as DashboardIn;
    expect(created.name).toBe('Servers');
    expect(created.visibility).toBe('private');
    expect(created.widgets).toEqual(sent);
    expect(go).toHaveBeenCalledWith(['/dashboards', 'new-one']);
  });

  it('says what is missing before a save, and the words of the server after', async () => {
    const fake = new FakeDashboards();
    fake.refuse = new ApiError(422, 'the dashboard is not valid: widgets[0]: there is no field attr:x');
    const { el, harness } = await open('/dashboards/new', fake);
    button(el, 'Add a widget').click();
    await settled(harness.fixture);
    (el.querySelector('form') as HTMLFormElement).dispatchEvent(new Event('submit'));
    await settled(harness.fixture);
    expect(el.querySelector('#d-name-err')?.textContent).toBe('Give the dashboard a name.');
    type(el, '#d-name', 'Bad');
    (el.querySelector('form') as HTMLFormElement).dispatchEvent(new Event('submit'));
    await settled(harness.fixture);
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('Widget 1 is not complete: Give the widget a title.');
    expect(fake.calls.some((c) => c[0] === 'create')).toBe(false);
    type(el, '#w-title', 'Apps');
    (el.querySelector('form') as HTMLFormElement).dispatchEvent(new Event('submit'));
    await settled(harness.fixture);
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('Widget 1: there is no field attr:x.');
  });

  it('changes a dashboard with its row version, shows what needs a fix, and deletes it', async () => {
    const { el, fake, harness } = await open('/dashboards/mine/edit');
    expect(fake.calls[0]).toEqual(['get', 'mine']);
    expect(el.querySelector('h1')?.textContent).toBe('Edit the dashboard');
    expect((el.querySelector('#d-name') as HTMLInputElement).value).toBe('Mine');
    expect(rows(el)).toEqual(['Servers', 'Gone']);
    expect(el.querySelector('ol.widgets .field-error')?.textContent).toBe('Needs a fix: group_by: there is no attribute gone');
    button(el, 'Edit widget 2').click();
    await settled(harness.fixture);
    // A field the class no longer has stays chosen, so the user sees it and picks another.
    expect((el.querySelector('#w-group') as HTMLSelectElement).value).toBe('attr:gone');
    type(el, '#w-group', 'created_at', 'change');
    await settled(harness.fixture);
    type(el, '#w-chart', 'line', 'change');
    const go = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    (el.querySelector('form') as HTMLFormElement).dispatchEvent(new Event('submit'));
    await settled(harness.fixture);
    const [, code, patch] = fake.calls.find((c) => c[0] === 'update') as [string, string, DashboardPatch];
    expect(code).toBe('mine');
    expect(patch.row_version).toBe(3);
    expect(patch.widgets?.[1]).toEqual({ title: 'Gone', kind: 'groups', saved_query: 'linux', group_by: 'created_at', top: 5, chart: 'line' });
    expect(go).toHaveBeenCalledWith(['/dashboards', 'mine']);

    button(el, 'Delete this dashboard').click();
    await settled(harness.fixture);
    button(el, 'Delete').click();
    await settled(harness.fixture);
    expect(fake.calls).toContainEqual(['remove', 'mine']);
    expect(go).toHaveBeenCalledWith(['/dashboards']);
  });

  it('opens a copy of a dashboard of someone else, and refuses to edit it', async () => {
    const fake = new FakeDashboards();
    fake.answer = dashboard({ mine: false, may_change: false, name: 'Overview' });
    const copy = await open('/dashboards/new?from=overview', fake);
    expect((copy.el.querySelector('#d-name') as HTMLInputElement).value).toBe('Copy of Overview');
    expect(rows(copy.el)).toEqual(['Servers', 'Gone']);
    TestBed.resetTestingModule();
    const { el } = await open('/dashboards/overview/edit', fake);
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('Only its owner or an administrator may change this dashboard.');
    expect(el.querySelector('form')).toBeNull();
  });
});
