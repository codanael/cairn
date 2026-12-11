import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { Router } from '@angular/router';
import { FilterField, Metamodel, QueryCheck, SearchPage, SearchQuery } from './api';
import { ApiError } from './api.service';
import { SearchApi } from './search-api';
import {
  LinkNode,
  Names,
  Places,
  commonClass,
  emptyState,
  fromAddress,
  fromQuery,
  linkOptions,
  missing,
  newContact,
  newField,
  newGroup,
  newLink,
  nextSort,
  placeError,
  sentence,
  toAddress,
  toQuery,
} from './search-query';
import { FakeApi, providers, settled } from './testing';

const TEAM_X = '019aaaaa-0000-7000-8000-0000000000aa';

/** The example of design section 2.1: active servers that run an application owned by team X. */
const EXAMPLE: SearchQuery = {
  v: 1,
  class: 'server',
  where: {
    and: [
      { field: 'lifecycle', op: 'eq', value: 'active' },
      { rel: 'runs_on', direction: 'in', where: { rel: 'contains', direction: 'in', where: { contact: 'owner', party: TEAM_X } } },
    ],
  },
  columns: ['name', 'organization', 'attr:os_family', 'eol_status'],
  sort: [{ field: 'name', dir: 'asc' }],
};

/** The example built as the screen builds it: node by node. */
function exampleState() {
  const state = emptyState();
  state.cls = 'server';
  const lifecycle = newField('lifecycle');
  lifecycle.op = 'eq';
  lifecycle.value = 'active';
  const hosts = newLink('runs_on', 'in');
  const app = newLink('contains', 'in');
  const owner = newContact('owner');
  owner.party = TEAM_X;
  app.inner.items.push(owner);
  hosts.inner.items.push(app);
  state.root.items.push(lifecycle, hosts);
  state.columns = ['name', 'organization', 'attr:os_family', 'eol_status'];
  state.sort = [{ field: 'name', dir: 'asc' }];
  return { state, lifecycle, hosts, app, owner };
}

const MODEL: Metamodel = {
  version: 1,
  classes: [
    { code: 'ci', label: 'Configuration item', parent: null, attributes: [], deprecated: false, depth: 0, description: null, is_abstract: true, items: 0 },
    { code: 'host', label: 'Host', parent: 'ci', attributes: [], deprecated: false, depth: 1, description: null, is_abstract: true, items: 0 },
    { code: 'server', label: 'Server', parent: 'host', attributes: [], deprecated: false, depth: 2, description: null, is_abstract: false, items: 0 },
    { code: 'virtual_machine', label: 'Virtual machine', parent: 'host', attributes: [], deprecated: false, depth: 2, description: null, is_abstract: false, items: 0 },
    { code: 'application', label: 'Application', parent: 'ci', attributes: [], deprecated: false, depth: 1, description: null, is_abstract: false, items: 0 },
    { code: 'application_instance', label: 'Application instance', parent: 'ci', attributes: [], deprecated: false, depth: 1, description: null, is_abstract: false, items: 0 },
  ],
  rel_types: [
    { code: 'runs_on', forward_label: 'runs on', reverse_label: 'hosts', impact_flows: 'to_source', is_containment: false, is_symmetric: false, provider_mode: 'any_of', relationships: 0 },
    { code: 'contains', forward_label: 'contains', reverse_label: 'is contained in', impact_flows: 'to_target', is_containment: true, is_symmetric: false, provider_mode: 'any_of', relationships: 0 },
    { code: 'connected_to', forward_label: 'is connected to', reverse_label: 'is connected to', impact_flows: 'none', is_containment: false, is_symmetric: true, provider_mode: 'any_of', relationships: 0 },
  ],
  rel_rules: [
    { rel_type: 'runs_on', source_class: 'virtual_machine', target_class: 'server', impact_flows: null, max_targets: 1 },
    { rel_type: 'runs_on', source_class: 'application_instance', target_class: 'host', impact_flows: null, max_targets: 1 },
    { rel_type: 'contains', source_class: 'application', target_class: 'application_instance', impact_flows: null, max_targets: null },
    { rel_type: 'connected_to', source_class: 'host', target_class: 'host', impact_flows: null, max_targets: null },
  ],
};

const FIELDS: FilterField[] = [
  { field: 'name', label: 'Name', kind: 'text', data_type: null, operators: ['eq', 'ne', 'in', 'contains', 'starts_with', 'ends_with', 'is_set'], values: null, sortable: true },
  {
    field: 'lifecycle',
    label: 'Lifecycle',
    kind: 'list',
    data_type: null,
    operators: ['eq', 'ne', 'in', 'is_set'],
    values: [
      { code: 'planned', label: 'Planned' },
      { code: 'active', label: 'Active' },
    ],
    sortable: true,
  },
  { field: 'organization', label: 'Organization', kind: 'org', data_type: null, operators: ['eq', 'in', 'is_set'], values: null, sortable: true },
  { field: 'attr:cpu_count', label: 'CPU count', kind: 'number', data_type: 'int', operators: ['eq', 'ne', 'lt', 'le', 'gt', 'ge', 'between', 'in', 'is_set'], values: null, sortable: true },
  { field: 'last_seen_at', label: 'Last seen', kind: 'timestamp', data_type: null, operators: ['eq', 'lt', 'is_set', 'older_than'], values: null, sortable: true },
];

function names(extra: Partial<Names> = {}): Names {
  return {
    classLabel: (code) => MODEL.classes.find((c) => c.code === code)?.label ?? code,
    field: (node) => FIELDS.find((f) => f.field === node.field),
    link: (node) => linkOptions(MODEL, ['ci']).find((o) => o.rel === node.rel && o.direction === node.direction),
    role: (code) => (code === 'owner' ? 'Owner' : code),
    party: () => 'Team X',
    organization: () => 'Finance',
    ...extra,
  };
}

describe('the query of the search screen', () => {
  it('builds the example of the design from the form, without JSON', () => {
    expect(toQuery(exampleState().state)).toEqual(EXAMPLE);
  });

  it('reads the example back into the same form and the same query', () => {
    const state = fromQuery(EXAMPLE);
    expect(state.cls).toBe('server');
    expect(state.root.match).toBe('all');
    expect(state.root.items.map((n) => n.kind)).toEqual(['field', 'link']);
    const link = state.root.items[1] as LinkNode;
    expect(link.rel).toBe('runs_on');
    expect(link.direction).toBe('in');
    expect((link.inner.items[0] as LinkNode).inner.items[0]).toMatchObject({ kind: 'contact', role: 'owner', party: TEAM_X });
    expect(toQuery(state)).toEqual(EXAMPLE);
  });

  it('keeps groups, none-of groups, counts, empty values and options through a round trip', () => {
    const queries: SearchQuery[] = [
      { v: 1 },
      { v: 1, text: 'db-prod 10.1.', include_obsolete: true },
      { v: 1, where: { field: 'name', op: 'contains', value: 'db' } },
      { v: 1, where: { or: [{ field: 'name', op: 'contains', value: 'db' }] } },
      { v: 1, where: { not: { field: 'attr:fqdn', op: 'is_set' } } },
      { v: 1, where: { field: 'attr:fqdn', op: 'is_set', value: false } },
      { v: 1, where: { not: { or: [{ field: 'name', op: 'eq', value: 'a' }, { field: 'name', op: 'eq', value: 'b' }] } } },
      {
        v: 1,
        class: 'host',
        where: {
          and: [
            { or: [{ field: 'attr:cpu_count', op: 'between', value: [2, 8] }, { field: 'organization', op: 'eq', value: TEAM_X, subtree: true }] },
            { and: [{ field: 'last_seen_at', op: 'older_than', value: 'P30D' }] },
            { rel: 'connected_to', count: { op: 'eq', value: 0 } },
            { rel: 'runs_on', direction: 'in', count: { op: 'ge', value: 2 }, link: { field: 'attr:port', op: 'eq', value: 443 } },
            { contact: 'support_team', party: TEAM_X, members: true },
            { contact: 'owner' },
          ],
        },
        sort: [{ field: 'attr:cpu_count', dir: 'desc' }],
      },
    ];
    for (const q of queries) {
      expect(toQuery(fromQuery(q))).toEqual(q);
    }
  });

  it('leaves out empty groups, the default columns and a single condition’s group', () => {
    const state = emptyState();
    state.root.items.push(newGroup('any', [newGroup()]));
    state.columns = ['name', 'class', 'lifecycle', 'organization', 'criticality', 'eol_status'];
    expect(toQuery(state)).toEqual({ v: 1 });
    const name = newField('name');
    name.op = 'contains';
    name.value = 'db';
    state.root.items.push(name);
    expect(toQuery(state)).toEqual({ v: 1, where: { field: 'name', op: 'contains', value: 'db' } });
  });

  it('keeps the query in the address and reads it back', () => {
    const address = toAddress(EXAMPLE);
    expect(address).not.toContain('\n');
    expect(fromAddress(address)).toEqual(EXAMPLE);
    // Through the URL encoding of a browser too.
    const url = new URL(`http://cairn.test/ui/search?query=${encodeURIComponent(address)}`);
    expect(toQuery(fromQuery(fromAddress(url.searchParams.get('query')) as SearchQuery))).toEqual(EXAMPLE);
    expect(fromAddress(null)).toBeNull();
    expect(() => fromAddress('{not json')).toThrow('The search in the address of the page is not valid.');
    expect(() => fromAddress('[1]')).toThrow('not valid');
  });

  it('says what a condition misses before it asks the server', () => {
    const state = emptyState();
    const blank = newField();
    const noValue = newField('name');
    noValue.op = 'eq';
    const half = newField('attr:cpu_count');
    half.op = 'between';
    half.value = [2, null];
    const set = newField('attr:fqdn');
    set.op = 'is_set';
    const link = newLink();
    const contact = newContact();
    state.root.items.push(blank, noValue, half, set, link, contact);
    const out = missing(state);
    expect(out.get(blank.key)).toBe('Choose a field.');
    expect(out.get(noValue.key)).toBe('Enter a value.');
    expect(out.get(half.key)).toBe('Enter both values.');
    expect(out.has(set.key)).toBe(false);
    expect(out.get(link.key)).toBe('Choose how the item is linked.');
    expect(out.get(contact.key)).toBe('Choose a role.');
  });

  it('puts an error of the server on its condition, or on the class, or on the whole query', () => {
    const { state, lifecycle, app, owner } = exampleState();
    const places: Places = new Map();
    toQuery(state, places);
    expect(placeError('where.and[0].value: the value must be one of: active', places)).toEqual({
      key: lifecycle.key,
      top: null,
      message: 'The value must be one of: active.',
    });
    expect(placeError('where.and[1].where.where.party: must be the id of a person or a team (a UUID)', places).key).toBe(owner.key);
    expect(placeError('where.and[1].where.rel: there is no relationship type x', places).key).toBe(app.key);
    expect(placeError('class: there is no class serv', places)).toEqual({ key: null, top: 'class', message: 'There is no class serv.' });
    expect(placeError('a query has 50 conditions at most', places)).toEqual({ key: null, top: null, message: 'A query has 50 conditions at most.' });
  });

  it('offers the links of the rules, from either end, and the class of the fields at the other end', () => {
    const server = linkOptions(MODEL, ['server']);
    const hosts = server.find((o) => o.rel === 'runs_on' && o.direction === 'in');
    expect(hosts?.label).toBe('hosts');
    expect(hosts?.others).toEqual(['virtual_machine', 'application_instance']);
    expect(server.find((o) => o.rel === 'connected_to')?.direction).toBeNull();
    expect(server.some((o) => o.rel === 'contains')).toBe(false);
    expect(commonClass(MODEL, ['virtual_machine', 'application_instance'])).toBe('ci');
    expect(commonClass(MODEL, ['server', 'virtual_machine'])).toBe('host');
    const instance = linkOptions(MODEL, ['application_instance']);
    expect(instance.find((o) => o.rel === 'contains')).toEqual({ rel: 'contains', direction: 'in', label: 'is contained in', others: ['application'] });
    expect(instance.find((o) => o.rel === 'runs_on')?.label).toBe('runs on');
  });

  it('reads the query back in plain words', () => {
    expect(sentence(exampleState().state, names())).toBe(
      'Items of the class Server where Lifecycle is Active and the item hosts at least one item ' +
        '(where the item is contained in at least one item (where Team X has the role Owner)).',
    );
    const state = fromQuery({
      v: 1,
      text: 'db',
      include_obsolete: true,
      where: {
        or: [
          { field: 'attr:cpu_count', op: 'between', value: [2, 8] },
          { not: { field: 'last_seen_at', op: 'older_than', value: 'P30D' } },
          { rel: 'runs_on', direction: 'out', count: { op: 'eq', value: 0 } },
          { field: 'organization', op: 'eq', value: TEAM_X, subtree: true },
        ],
      },
    });
    expect(sentence(state, names())).toBe(
      'All items that hold the words “db”, where CPU count is between 2 and 8 or not (Last seen is more than 30 days ago) ' +
        'or the item runs on no item or Organization is Finance or below it, retired and disposed items included.',
    );
    expect(sentence(emptyState(), names())).toBe('All items.');
  });

  it('turns the sort of a column around on a second click', () => {
    expect(nextSort(null, 'name')).toEqual([{ field: 'name', dir: 'desc' }]);
    expect(nextSort([{ field: 'name', dir: 'desc' }], 'name')).toEqual([{ field: 'name', dir: 'asc' }]);
    expect(nextSort([{ field: 'name', dir: 'desc' }], 'organization')).toEqual([{ field: 'organization', dir: 'asc' }]);
  });
});

class FakeSearch implements Partial<SearchApi> {
  searches: [SearchQuery, number, number][] = [];
  checks: SearchQuery[] = [];
  result: QueryCheck = { valid: true, errors: [] };
  page: SearchPage | ApiError = {
    total: 1,
    limit: 50,
    offset: 0,
    columns: ['name', 'organization', 'lifecycle'],
    items: [{ id: 'c-1', cells: { name: 'demo-srv-db-01', organization: { id: 'o-1', name: 'Infrastructure' }, lifecycle: 'active' } }],
  };

  search(query: SearchQuery, limit: number, offset: number): Promise<SearchPage> {
    this.searches.push([query, limit, offset]);
    return this.page instanceof ApiError ? Promise.reject(this.page) : Promise.resolve(this.page);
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
  getTeam() {
    return Promise.resolve({ name: 'Team X' } as never);
  }
}

async function open(url: string, fake = new FakeSearch()) {
  TestBed.configureTestingModule({ providers: [...providers(new Api()), { provide: SearchApi, useValue: fake }] });
  const harness = await RouterTestingHarness.create(url);
  await settled(harness.fixture);
  return { harness, fake, el: harness.routeNativeElement as HTMLElement };
}

describe('Search page', () => {
  it('opens the search of its address: the form, the sentence and the results', async () => {
    const { el, fake } = await open(`/search?query=${encodeURIComponent(toAddress(EXAMPLE))}&offset=50`);
    expect(fake.searches).toEqual([[EXAMPLE, 50, 50]]);
    expect((el.querySelector('#s-class') as HTMLSelectElement).value).toBe('server');
    expect(el.querySelector('#s-sentence')?.textContent).toContain('Items of the class Server where Lifecycle is Active and the item hosts at least one item');
    expect(el.querySelector('#s-sentence')?.textContent).toContain('Team X has the role Owner');
    const legends = [...el.querySelectorAll('legend')].map((l) => l.textContent?.trim());
    expect(legends).toEqual(expect.arrayContaining(['Conditions', 'Condition 1', 'Linked item 2', 'Linked item 2.1', 'Contact 2.1.1']));
    const cells = [...el.querySelectorAll('tbody tr')].map((r) => [...r.children].map((c) => c.textContent?.trim()));
    expect(cells).toEqual([['demo-srv-db-01', 'Infrastructure', 'Active']]);
    expect(el.querySelector('tbody a')?.getAttribute('href')).toBe('/cis/c-1');
    expect(el.querySelector('th[aria-sort="ascending"]')?.textContent?.trim()).toBe('Name');
  });

  it('checks a search first and shows an error on its condition', async () => {
    const { el, fake, harness } = await open('/search');
    expect(fake.searches).toEqual([[{ v: 1 }, 50, 0]]);
    (el.querySelector('button[id$="-add"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    const field = el.querySelector('select[id$="-first"]') as HTMLSelectElement;
    field.value = 'lifecycle';
    field.dispatchEvent(new Event('change'));
    await settled(harness.fixture);
    const value = el.querySelector('select[id$="-value"]') as HTMLSelectElement;
    value.value = 'active';
    value.dispatchEvent(new Event('change'));
    await settled(harness.fixture);
    fake.result = { valid: false, errors: ['where.value: the value must be one of: planned'] };
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(fake.checks).toEqual([{ v: 1, where: { field: 'lifecycle', op: 'eq', value: 'active' } }]);
    expect(el.querySelector('.field-error')?.textContent).toBe('The value must be one of: planned.');
    expect(fake.searches.length).toBe(1);
    fake.result = { valid: true, errors: [] };
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(fake.searches.at(-1)?.[0]).toEqual({ v: 1, where: { field: 'lifecycle', op: 'eq', value: 'active' } });
  });

  it('says when the address holds no valid search, and when the search is too slow', async () => {
    const bad = await open('/search?query=%7Bnope');
    expect(bad.el.querySelector('[role="alert"]')?.textContent).toContain('The search in the address of the page is not valid.');
    TestBed.resetTestingModule();
    const slow = new FakeSearch();
    slow.page = new ApiError(503, 'this search takes too long; add a class or a condition');
    const { el } = await open('/search', slow);
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('This search takes too long; add a class or a condition.');
  });

  it('does not run an incomplete condition', async () => {
    const { el, fake, harness } = await open('/search');
    (el.querySelector('button[id$="-add"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(fake.checks).toEqual([]);
    expect(el.querySelector('.field-error')?.textContent).toBe('Choose a field.');
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('Some conditions are not complete');
  });
});

/** A promise that the test settles when it wants: for answers that come back out of order. */
function later<T>() {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((r) => (resolve = r));
  return { promise, resolve };
}

function typeText(el: HTMLElement, text: string): void {
  const input = el.querySelector('#s-text') as HTMLInputElement;
  input.value = text;
  input.dispatchEvent(new Event('input'));
}

function searchUrl(query: SearchQuery): string {
  return `/search?query=${encodeURIComponent(toAddress(query))}`;
}

describe('the address of the search screen, whatever it holds', () => {
  const hostile = [
    '{"v":1,"where":"x"}',
    '{"v":1,"where":{"and":5}}',
    '{"v":1,"where":{"and":[null]}}',
    '{"v":1,"where":{"or":[{"field":1,"op":"eq"}]}}',
    '{"v":1,"where":{"nothing":true}}',
    '{"v":1,"where":{"rel":"runs_on","count":{"op":"eq","value":"1"}}}',
    '{"v":1,"where":{"rel":"runs_on","direction":"up"}}',
    '{"v":1,"where":{"contact":"owner","party":{"id":1}}}',
    '{"v":1,"class":{"code":"server"}}',
    '{"v":1,"text":5}',
    '{"v":1,"columns":"name"}',
    '{"v":1,"sort":5}',
    '{"v":1,"sort":[{"field":"name","dir":"up"}]}',
    '{"v":1,"include_obsolete":"yes"}',
    '[]',
    '"query"',
    'null',
    `{"v":1,"where":${'{"not":'.repeat(5000)}{"field":"name","op":"is_set"}${'}'.repeat(5000)}}`,
    `{"v":1,"where":{"and":[${Array(1000).fill('{"field":"name","op":"is_set"}').join(',')}]}}`,
    `{"v":1,"text":"${'a'.repeat(70_000)}"}`,
  ];

  it('refuses a query of the wrong shape or size with a plain message', () => {
    for (const text of hostile) {
      expect(() => fromAddress(text), text.slice(0, 80)).toThrow('The search in the address of the page is not valid.');
    }
    expect(fromAddress(toAddress(EXAMPLE))).toEqual(EXAMPLE);
    // The engine, not the address, says what is wrong with a field or a value of the right shape.
    expect(fromAddress('{"v":1,"where":{"field":"nope","op":"eq","value":{"a":[1]}}}')).toEqual({ v: 1, where: { field: 'nope', op: 'eq', value: { a: [1] } } });
  });

  it('shows the message for every hostile address, runs no search, and does not stop', async () => {
    const { harness, fake, el } = await open('/search');
    for (const text of hostile) {
      await harness.navigateByUrl(`/search?query=${encodeURIComponent(text)}`);
      await settled(harness.fixture);
      expect(el.querySelector('[role="alert"]')?.textContent, text.slice(0, 80)).toContain('The search in the address of the page is not valid.');
    }
    expect(fake.searches.length).toBe(1); // the first one, of the empty address
    await harness.navigateByUrl(searchUrl({ v: 1, text: 'billing' }));
    await settled(harness.fixture);
    expect((el.querySelector('#s-text') as HTMLInputElement).value).toBe('billing');
    expect(el.querySelector('tbody')?.textContent).toContain('demo-srv-db-01');
  });

  it('shows a script in the address as text, never as a part of the page', async () => {
    const script = '<img src=x onerror="window.hacked=1"><script>window.hacked=1</script>';
    const { el } = await open(searchUrl({ v: 1, class: script, text: script, where: { field: script, op: 'eq', value: script } }));
    expect(el.querySelector('img')).toBeNull();
    expect(el.querySelector('script')).toBeNull();
    expect(el.querySelector('#s-sentence')?.textContent).toContain(script);
    expect((window as unknown as { hacked?: number }).hacked).toBeUndefined();
  });

  it('fills the form again on back and forward, and keeps it on another page of the same search', async () => {
    const a = searchUrl({ v: 1, text: 'alpha' });
    const { harness, el, fake } = await open(a);
    typeText(el, 'beta');
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(fake.searches.at(-1)?.[0]).toEqual({ v: 1, text: 'beta' });
    await harness.navigateByUrl(a); // back
    await settled(harness.fixture);
    expect((el.querySelector('#s-text') as HTMLInputElement).value).toBe('alpha');
    await harness.navigateByUrl(searchUrl({ v: 1, text: 'beta' })); // forward
    await settled(harness.fixture);
    expect((el.querySelector('#s-text') as HTMLInputElement).value).toBe('beta');
    expect(el.querySelector('#s-sentence')?.textContent).toContain('beta');
    // Words typed but not searched stay when the person goes to the next page of the results.
    typeText(el, 'gamma');
    await harness.navigateByUrl(`${searchUrl({ v: 1, text: 'beta' })}&offset=50`);
    await settled(harness.fixture);
    expect((el.querySelector('#s-text') as HTMLInputElement).value).toBe('gamma');
    expect(fake.searches.at(-1)).toEqual([{ v: 1, text: 'beta' }, 50, 50]);
  });
});

describe('the search screen with answers out of order', () => {
  it('follows the newer search when the check of an older one comes back last', async () => {
    const fake = new FakeSearch();
    const checks: ReturnType<typeof later<QueryCheck>>[] = [];
    fake.check = (query) => {
      fake.checks.push(query);
      const answer = later<QueryCheck>();
      checks.push(answer);
      return answer.promise;
    };
    const { harness, el } = await open('/search', fake);
    typeText(el, 'older');
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    typeText(el, 'newer');
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    expect(checks.length).toBe(2);
    checks[1].resolve({ valid: true, errors: [] });
    await settled(harness.fixture);
    checks[0].resolve({ valid: true, errors: [] });
    await settled(harness.fixture);
    expect(fake.searches.at(-1)?.[0]).toEqual({ v: 1, text: 'newer' });
    expect(fake.searches.some(([q]) => q.text === 'older')).toBe(false);
    expect(TestBed.inject(Router).url).toContain(encodeURIComponent('"newer"'));
  });

  it('keeps the message of a bad address when the answer of the search before it comes back late', async () => {
    const fake = new FakeSearch();
    const answer = later<SearchPage>();
    fake.search = (query, limit, offset) => {
      fake.searches.push([query, limit, offset]);
      return answer.promise;
    };
    const { harness, el } = await open(searchUrl({ v: 1, text: 'slow' }), fake);
    await harness.navigateByUrl('/search?query=%7Bnope');
    await settled(harness.fixture);
    answer.resolve(new FakeSearch().page as SearchPage);
    await settled(harness.fixture);
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('The search in the address of the page is not valid.');
    expect(el.querySelector('table')).toBeNull();
  });
});

describe('the search screen when the class changes', () => {
  const SERVER_FIELDS = FIELDS;
  const APP_FIELDS = FIELDS.filter((f) => !f.field.startsWith('attr:'));

  it('clears the conditions, columns and sort keys on fields the new class does not have', async () => {
    const fake = new FakeSearch();
    fake.fields = (code?: string) => Promise.resolve(code === 'application' ? APP_FIELDS : SERVER_FIELDS);
    const query: SearchQuery = {
      v: 1,
      class: 'server',
      where: { and: [{ field: 'attr:cpu_count', op: 'gt', value: 8 }, { field: 'lifecycle', op: 'eq', value: 'active' }] },
      columns: ['name', 'attr:cpu_count'],
      sort: [{ field: 'attr:cpu_count', dir: 'desc' }],
    };
    const { harness, el } = await open(searchUrl(query), fake);
    expect(el.querySelector('#s-sentence')?.textContent).toContain('CPU count');
    const cls = el.querySelector('#s-class') as HTMLSelectElement;
    cls.value = 'application';
    cls.dispatchEvent(new Event('change'));
    await settled(harness.fixture);
    const fields = [...el.querySelectorAll('select[id$="-first"]')].map((s) => (s as HTMLSelectElement).value);
    expect(fields).toEqual(['', 'lifecycle']);
    expect(el.querySelector('#s-sentence')?.textContent).not.toContain('CPU count');
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(el.querySelector('.field-error')?.textContent).toBe('Choose a field.');
    const fieldSelect = el.querySelector('select[id$="-first"]') as HTMLSelectElement;
    fieldSelect.value = 'name';
    fieldSelect.dispatchEvent(new Event('change'));
    await settled(harness.fixture);
    const value = el.querySelector('input[id$="-value"]') as HTMLInputElement;
    value.value = 'billing';
    value.dispatchEvent(new Event('input'));
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(fake.searches.at(-1)?.[0]).toEqual({
      v: 1,
      class: 'application',
      where: { and: [{ field: 'name', op: 'eq', value: 'billing' }, { field: 'lifecycle', op: 'eq', value: 'active' }] },
      columns: ['name'],
    });
  });

  it('puts an error about a whole group on the form, where it can be read', async () => {
    const fake = new FakeSearch();
    const query: SearchQuery = { v: 1, where: { and: [{ field: 'name', op: 'is_set' }, { or: [{ field: 'name', op: 'is_set' }, { field: 'lifecycle', op: 'is_set' }] }] } };
    const { harness, el } = await open(searchUrl(query), fake);
    fake.result = { valid: false, errors: ['where.and[1]: groups may be nested 5 levels deep at most'] };
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(el.querySelector('form [role="alert"]')?.textContent).toContain('Groups may be nested 5 levels deep at most.');
  });

  it('moves the focus to the class when the error is about the class', async () => {
    const fake = new FakeSearch();
    const { harness, el } = await open('/search', fake);
    fake.result = { valid: false, errors: ['class: there is no class nope'] };
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    await new Promise((r) => setTimeout(r));
    expect(el.querySelector('#s-class-err')?.textContent).toBe('There is no class nope.');
    expect(document.activeElement?.id).toBe('s-class');
  });
});
