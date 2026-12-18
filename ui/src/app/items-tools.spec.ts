import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { CiPage, FilterField, QueryCheck, SavedQuery, SearchPage, SearchQuery } from './api';
import { BULK_STATE } from './bulk-api';
import { CiList } from './ci-list';
import { tickedQuery } from './items-bulk';
import { LIST_COLUMNS, listQuery, moreOf } from './items-view-run';
import { Rights } from './rights';
import { SavedQueriesApi } from './saved-queries-api';
import { SearchApi } from './search-api';
import { FakeApi, ci, providers, settled } from './testing';

// UX plan step U10: tick boxes and the bulk bar, "Columns", "As of", "Export", "More filters" and "Peek" on the item
// list.

const NO_FILTERS = { q: '', everywhere: false, cls: '', organization: '', withSubs: true, criticality: '', eolStatus: '', productModel: '', showRetired: false };

const FIELDS: FilterField[] = [
  { field: 'name', label: 'Name', kind: 'text', operators: ['eq', 'contains'], data_type: null, sortable: true },
  { field: 'lifecycle', label: 'Lifecycle', kind: 'list', operators: ['eq'], data_type: null, sortable: true, values: [{ code: 'active', label: 'Active' }] },
  { field: 'attr:os_family', label: 'OS family', kind: 'text', operators: ['eq', 'contains'], data_type: null, sortable: true },
] as FilterField[];

function row(id: string, name: string) {
  return { id, name, class: 'server', lifecycle: 'active', created_at: '2026-12-01T10:00:00Z', updated_at: '2026-12-02T11:30:00Z' };
}

interface Setup {
  reader?: boolean;
  found?: SearchPage;
  check?: QueryCheck;
  /** The answer of the server for a saved search, by its code. */
  saved?: (code: string) => Promise<SavedQuery>;
  /** The search fails with this error. */
  fail?: unknown;
}

function savedSearch(code: string, query: SearchQuery): SavedQuery {
  return { code, name: `Saved ${code}`, favourite: false, mine: true, query } as SavedQuery;
}

async function open(url: string, setup: Setup = {}) {
  localStorage.clear();
  const api = new FakeApi();
  api.page = { items: [row('c1', 'db01'), row('c2', 'db02')], total: 2, limit: 50, offset: 0 } as CiPage;
  api.ci = ci('c1', 'db01', 'server', { os_family: 'linux' });
  const searches: SearchQuery[] = [];
  const checks: SearchQuery[] = [];
  const fieldsOf: string[] = [];
  const savedCalls: string[] = [];
  const saved = setup.saved;
  TestBed.configureTestingModule({
    providers: [
      ...providers(api),
      ...(setup.reader ? [{ provide: Rights, useValue: { can: () => false, canWriteOrg: () => false, isAdmin: () => false, readOrganizations: () => [], organizationsPending: () => false } }] : []),
      ...(saved
        ? [
            {
              provide: SavedQueriesApi,
              useValue: {
                list: () => Promise.resolve({ items: [], total: 0 }),
                get: (code: string) => {
                  savedCalls.push(code);
                  return saved(code);
                },
              },
            },
          ]
        : []),
      {
        provide: SearchApi,
        useValue: {
          search: (query: SearchQuery) => {
            searches.push(query);
            if (setup.fail) {
              return Promise.reject(setup.fail);
            }
            return Promise.resolve(setup.found ?? { columns: [], items: [], limit: 50, offset: 0, total: 0 });
          },
          fields: (cls: string) => {
            fieldsOf.push(cls);
            return Promise.resolve(FIELDS);
          },
          metamodel: () => Promise.reject(new Error('not needed')),
          check: (query: SearchQuery) => {
            checks.push(query);
            return Promise.resolve(setup.check ?? { valid: true, errors: [] });
          },
        },
      },
    ],
  });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl(url, CiList);
  for (let i = 0; i < 3; i++) {
    await settled(harness.fixture);
  }
  return { harness, api, searches, checks, fieldsOf, savedCalls, el: harness.routeNativeElement as HTMLElement };
}

const text = (el: Element | null | undefined) => (el?.textContent ?? '').replace(/\s+/g, ' ').trim();
const button = (el: HTMLElement, name: string) => Array.from(el.querySelectorAll('button')).find((b) => text(b) === name) as HTMLButtonElement;

function tick(el: HTMLElement, label: string): void {
  const box = el.querySelector(`input[aria-label="${label}"]`) as HTMLInputElement;
  box.checked = !box.checked;
  box.dispatchEvent(new Event('change'));
}

describe('the item list: the query of its tools', () => {
  it('reads the conditions, the columns and the date of ?query=, and nothing else', () => {
    expect(moreOf(null)).toBeNull();
    expect(moreOf('{"v":1}')).toBeNull();
    expect(moreOf('{"v":1,"class":"server","columns":["name"],"at":"2026-01-01"}')).toEqual({ columns: ['name'], at: '2026-01-01' });
    expect(() => moreOf('not a query')).toThrow('The search in the address of the page is not valid.');
  });

  it('adds the conditions to those of the view and of the filters, and asks for the chosen columns and the date', () => {
    const where = { field: 'attr:os_family', op: 'eq', value: 'linux' } as const;
    const q = listQuery({ v: 1, where: { field: 'class', op: 'eq', value: 'server' } }, { ...NO_FILTERS, q: 'db' }, { where, columns: ['name', 'attr:os_family'], at: '2026-01-01' });
    expect(q.where).toEqual({ and: [{ and: [{ field: 'class', op: 'eq', value: 'server' }, { field: 'name', op: 'contains', value: 'db' }] }, where] });
    expect(q.at).toBe('2026-01-01');
    expect(q.columns?.slice(0, 2)).toEqual(['name', 'attr:os_family']);
    expect(q.columns).toContain('updated_at');
    expect(listQuery({ v: 1 }, NO_FILTERS, null).at).toBeUndefined();
  });
});

describe('the item list: tick boxes and the bulk bar', () => {
  it('a writer ticks two items and opens "Change items" with them', async () => {
    const { harness, el } = await open('/');
    expect(el.querySelector('app-items-bulk')).toBeNull();
    tick(el, 'Tick db01');
    tick(el, 'Tick db02');
    await settled(harness.fixture);
    await settled(harness.fixture);
    const bar = el.querySelector('app-items-bulk') as HTMLElement;
    expect(text(bar)).toContain('2 ticked');
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    button(bar, 'Change…').click();
    expect(navigate).toHaveBeenCalledWith(['/bulk/update'], { state: { [BULK_STATE]: { ids: ['c1', 'c2'] } } });
    button(bar, 'Delete…').click();
    expect(navigate).toHaveBeenCalledWith(['/bulk/delete'], { state: { [BULK_STATE]: { ids: ['c1', 'c2'] } } });
  });

  it('ticks the whole page from the header, and "Clear the ticks" takes the bar away', async () => {
    const { harness, el } = await open('/');
    tick(el, 'Tick every item of this page');
    await settled(harness.fixture);
    await settled(harness.fixture);
    expect(text(el.querySelector('app-items-bulk'))).toContain('2 ticked');
    expect((el.querySelector('input[aria-label="Tick db02"]') as HTMLInputElement).checked).toBe(true);
    button(el, 'Clear the ticks').click();
    await settled(harness.fixture);
    expect(el.querySelector('app-items-bulk')).toBeNull();
    expect((el.querySelector('input[aria-label="Tick db02"]') as HTMLInputElement).checked).toBe(false);
  });

  it('a new list takes the ticks away; another page of the same list keeps them', async () => {
    const { harness, el } = await open('/');
    tick(el, 'Tick db01');
    await settled(harness.fixture);
    await harness.navigateByUrl('/?offset=50');
    await settled(harness.fixture);
    expect(text(el.querySelector('app-items-bulk'))).toContain('1 ticked');
    await harness.navigateByUrl('/?offset=50&class=server');
    await settled(harness.fixture);
    expect(el.querySelector('app-items-bulk')).toBeNull();
  });

  it('a reader sees no tick box and no bulk bar', async () => {
    const { el } = await open('/', { reader: true });
    expect(el.querySelector('tbody tr')).not.toBeNull();
    expect(el.querySelectorAll('input[type=checkbox].c-tick').length).toBe(0);
  });
});

describe('the item list: columns, as of a date, export', () => {
  const found: SearchPage = {
    columns: [],
    items: [{ id: 'c1', cells: { name: 'db01', class: 'server', lifecycle: 'active', 'attr:os_family': 'linux', updated_at: '2026-12-02T11:30:00Z' } }],
    limit: 50,
    offset: 0,
    total: 1,
  };

  it('shows the chosen columns of the address, with the labels of their fields, through the engine', async () => {
    const more = encodeURIComponent(JSON.stringify({ v: 1, columns: ['name', 'lifecycle', 'attr:os_family'] }));
    const { searches, el } = await open(`/?query=${more}`, { found });
    expect(searches[0].columns).toContain('attr:os_family');
    expect(Array.from(el.querySelectorAll('thead th')).map((h) => text(h))).toEqual(['Name', 'Lifecycle', 'OS family']);
    expect(text(el.querySelector('tbody tr'))).toContain('linux');
    expect(text(el.querySelector('tbody tr'))).toContain('Active');
  });

  it('"Columns" starts from the columns of the list and puts the new list in the address', async () => {
    const { harness, el } = await open('/');
    button(el, 'Columns').click();
    await settled(harness.fixture);
    await settled(harness.fixture);
    const shown = Array.from(el.querySelectorAll('#l-columns li span')).map((x) => text(x));
    expect(shown.length).toBe(LIST_COLUMNS.length);
    expect(shown[0]).toBe('Name');
    (el.querySelector('#l-add-column') as HTMLSelectElement).value = 'attr:os_family';
    button(el, 'Add').click();
    await settled(harness.fixture);
    const query = JSON.parse(new URL(TestBed.inject(Router).url, 'http://x').searchParams.get('query') ?? '{}') as SearchQuery;
    expect(query.columns).toEqual([...LIST_COLUMNS, 'attr:os_family']);
  });

  it('as of a date: the banner, links to the item as it was, no tick box and no Peek; "Back to today" leaves it', async () => {
    const more = encodeURIComponent(JSON.stringify({ v: 1, at: '2026-06-01T08:00:00Z' }));
    const { harness, searches, el } = await open(`/?query=${more}`, { found });
    expect(searches[0].at).toBe('2026-06-01T08:00:00Z');
    expect(text(el.querySelector('#l-as-of'))).toContain('The CMDB as it was on 1 June 2026');
    expect(el.querySelector('tbody a')?.getAttribute('href')).toBe('/cis/c1/at?at=2026-06-01T08:00:00Z');
    expect(el.querySelectorAll('.c-tick').length).toBe(0);
    expect(el.querySelectorAll('.c-peek').length).toBe(0);
    button(el, 'Back to today').click();
    await settled(harness.fixture);
    expect(TestBed.inject(Router).url).toBe('/');
  });

  it('"Export" downloads the list as the table shows it', async () => {
    const { harness, el } = await open('/?class=server');
    const exportFile = vi.fn().mockResolvedValue({ blob: new Blob(['x']), name: 'cairn-items.csv' });
    (TestBed.inject(SearchApi) as unknown as { exportFile: typeof exportFile }).exportFile = exportFile;
    const url = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:x');
    button(el, 'Export').click();
    await settled(harness.fixture);
    button(el, 'Download').click();
    await settled(harness.fixture);
    const query = exportFile.mock.calls[0][0] as SearchQuery;
    expect(query.class).toBe('server');
    expect(query.columns).toEqual(LIST_COLUMNS);
    expect(text(el.querySelector('#l-export [role=status]'))).toBe('Downloaded cairn-items.csv.');
    url.mockRestore();
  });
});

describe('the item list: "More filters"', () => {
  it('opens the condition builder, checks the conditions and puts them in the address', async () => {
    const { harness, checks, el } = await open('/?class=server');
    const more = button(el, 'More filters');
    expect(more.getAttribute('aria-expanded')).toBe('false');
    more.click();
    await settled(harness.fixture);
    await settled(harness.fixture);
    expect(el.querySelector('#l-filters app-condition-builder')).not.toBeNull();
    // An empty condition is not complete: nothing is sent.
    button(el, 'Add a condition').click();
    await settled(harness.fixture);
    button(el, 'Apply the filters').click();
    await settled(harness.fixture);
    expect(text(el.querySelector('#l-filters [role=alert]'))).toContain('not complete');
    expect(checks.length).toBe(0);
  });

  it('reads the conditions of the address back above the list, with their count on the button', async () => {
    const more = encodeURIComponent(JSON.stringify({ v: 1, where: { field: 'attr:os_family', op: 'eq', value: 'linux' } }));
    const { searches, el } = await open(`/?class=server&query=${more}`);
    expect(searches[0].where).toEqual({ field: 'attr:os_family', op: 'eq', value: 'linux' });
    expect(text(button(el, 'More filters (1)'))).toBe('More filters (1)');
    expect(text(el.querySelector('#l-sentence'))).toContain('OS family');
  });

  it('says so when ?query= is not a query', async () => {
    const { el } = await open('/?query=nonsense');
    expect(text(el.querySelector('[role=alert]'))).toBe('The search in the address of the page is not valid.');
  });
});

describe('the item list: "Peek"', () => {
  it('opens the summary of the item in a drawer and keeps the list; closing it gives the list back', async () => {
    const { harness, el } = await open('/');
    const peek = el.querySelector('button[aria-label="Peek at db01"]') as HTMLButtonElement;
    expect(text(peek)).toBe('Peek');
    peek.click();
    await settled(harness.fixture);
    await settled(harness.fixture);
    const drawer = el.querySelector('dialog.c-drawer') as HTMLDialogElement;
    expect(text(drawer.querySelector('h2'))).toBe('db01');
    expect(text(drawer)).toContain('Lifecycle');
    expect(drawer.querySelector('a')?.getAttribute('href')).toBe('/cis/c1');
    expect(TestBed.inject(Router).url).toBe('/');
    (drawer.querySelector('button[aria-label=Close]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(el.querySelector('dialog.c-drawer')).toBeNull();
    expect(el.querySelector('tbody tr')).not.toBeNull();
  });
});

describe('the item list: a view, its class and its date, and the errors', () => {
  const found: SearchPage = {
    columns: [],
    items: [
      { id: 'c1', cells: { name: 'db01', class: 'server', lifecycle: 'active', updated_at: '2026-12-02T11:30:00Z' } },
      { id: 'c2', cells: { name: 'db02', class: 'server', lifecycle: 'active', updated_at: '2026-12-02T11:30:00Z' } },
    ],
    limit: 50,
    offset: 0,
    total: 2,
  };
  const AT = '2026-06-01T08:00:00Z';

  it('a saved search with a date shows the list as of that date: banner, links as it was, no tick box, no Peek', async () => {
    const { harness, searches, el } = await open('/?view=saved:old', { found, saved: (code) => Promise.resolve(savedSearch(code, { v: 1, class: 'server', at: AT })) });
    expect(searches[0].at).toBe(AT);
    expect(text(el.querySelector('#l-as-of'))).toContain('The CMDB as it was on 1 June 2026');
    expect(el.querySelector('tbody a')?.getAttribute('href')).toBe(`/cis/c1/at?at=${AT}`);
    expect(el.querySelectorAll('.c-tick').length).toBe(0);
    expect(el.querySelectorAll('.c-peek').length).toBe(0);
    // "Back to today" says "today" in the address: the date of the view no longer counts.
    button(el, 'Back to today').click();
    await settled(harness.fixture);
    await settled(harness.fixture);
    const query = JSON.parse(new URL(TestBed.inject(Router).url, 'http://x').searchParams.get('query') ?? '{}') as SearchQuery;
    expect(query.at).toBeNull();
    expect(searches[searches.length - 1].at).toBeNull();
    expect(el.querySelector('#l-as-of')).toBeNull();
    expect(el.querySelectorAll('.c-tick').length).toBeGreaterThan(0);
  });

  it('"Columns" and "More filters" use the class of the saved search of the view', async () => {
    const { harness, fieldsOf, el } = await open('/?view=saved:srv', { found, saved: (code) => Promise.resolve(savedSearch(code, { v: 1, class: 'server' })) });
    button(el, 'Columns').click();
    await settled(harness.fixture);
    expect(fieldsOf).toContain('server');
    expect(fieldsOf).not.toContain('ci');
  });

  it('"Export" holds the list of the last view, even when the answer for an older view comes last', async () => {
    const answers: Record<string, ((q: SavedQuery) => void)[]> = {};
    const { harness, savedCalls, el } = await open('/', {
      found,
      saved: (code) => new Promise<SavedQuery>((done) => (answers[code] = [...(answers[code] ?? []), done])),
    });
    await harness.navigateByUrl('/?view=saved:a');
    await harness.navigateByUrl('/?view=saved:b');
    await settled(harness.fixture);
    // The list and its tools both read each view: every answer for b, then every answer for a.
    const b = savedSearch('b', { v: 1, class: 'server' });
    const a = savedSearch('a', { v: 1, class: 'application' });
    answers['b'].forEach((done) => done(b));
    await settled(harness.fixture);
    answers['a'].forEach((done) => done(a));
    await settled(harness.fixture);
    await settled(harness.fixture);
    const exportFile = vi.fn().mockResolvedValue({ blob: new Blob(['x']), name: 'cairn-items.csv' });
    (TestBed.inject(SearchApi) as unknown as { exportFile: typeof exportFile }).exportFile = exportFile;
    const url = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:x');
    button(el, 'Export').click();
    await settled(harness.fixture);
    button(el, 'Download').click();
    await settled(harness.fixture);
    expect((exportFile.mock.calls[0][0] as SearchQuery).class).toBe('server');
    url.mockRestore();
    // Another page of the same list: only the list reads the view again (for its rows), not its tools.
    const before = savedCalls.length;
    await harness.navigateByUrl('/?view=saved:b&offset=50');
    await settled(harness.fixture);
    expect(savedCalls.length - before).toBe(1);
  });

  it('another error than a query of the address that is not valid gets the plain message, not its own text', async () => {
    const more = encodeURIComponent(JSON.stringify({ v: 1, columns: ['name'] }));
    const { el } = await open(`/?query=${more}`, { fail: new TypeError('x is undefined') });
    const alert = text(el.querySelector('[role=alert]'));
    expect(alert).not.toContain('x is undefined');
    expect(alert).toBe('The list of configuration items could not be loaded: the server cannot be reached.');
  });

  it('other columns keep the ticks', async () => {
    const { harness, el } = await open('/');
    tick(el, 'Tick db01');
    await settled(harness.fixture);
    const more = encodeURIComponent(JSON.stringify({ v: 1, columns: ['name', 'lifecycle'] }));
    await harness.navigateByUrl(`/?query=${more}`);
    await settled(harness.fixture);
    expect(text(el.querySelector('app-items-bulk'))).toContain('1 ticked');
  });
});

describe('the item list: "Export" of the ticked items', () => {
  it('asks for the items of the list with these ids, in groups of 200 ids at most', () => {
    const list: SearchQuery = { v: 1, class: 'server', where: { field: 'name', op: 'contains', value: 'db' }, columns: ['name'] };
    expect(tickedQuery(list, ['c1', 'c2'])).toEqual({ ...list, where: { and: [list.where, { field: 'id', op: 'in', value: ['c1', 'c2'] }] } });
    const ids = Array.from({ length: 450 }, (_, i) => `c${i}`);
    const many = tickedQuery({ v: 1 }, ids).where as { or: { value: string[] }[] };
    expect(many.or.map((x) => x.value.length)).toEqual([200, 200, 50]);
  });

  it('the bulk bar downloads the ticked items with the columns of the list', async () => {
    const { harness, el } = await open('/');
    tick(el, 'Tick db02');
    await settled(harness.fixture);
    await settled(harness.fixture);
    const bar = el.querySelector('app-items-bulk') as HTMLElement;
    const exportFile = vi.fn().mockResolvedValue({ blob: new Blob(['x']), name: 'cairn-items.csv' });
    (TestBed.inject(SearchApi) as unknown as { exportFile: typeof exportFile }).exportFile = exportFile;
    const url = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:x');
    button(bar, 'Export').click();
    await settled(harness.fixture);
    expect(text(bar.querySelector('#lb-export'))).toContain('the ticked items');
    button(bar, 'Download').click();
    await settled(harness.fixture);
    const query = exportFile.mock.calls[0][0] as SearchQuery;
    expect(query.where).toEqual({ field: 'id', op: 'in', value: ['c2'] });
    expect(query.columns).toEqual(LIST_COLUMNS);
    url.mockRestore();
  });
});
