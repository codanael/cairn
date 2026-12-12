import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { FilterField, Metamodel, QueryCheck, SearchPage, SearchQuery } from './api';
import { atDate, atOfInput, localInput } from './at-time';
import { SearchApi } from './search-api';
import { Names, asOfWords, emptyState, fromAddress, fromQuery, placeError, sentence, toAddress, toQuery } from './search-query';
import { FakeApi, providers, settled } from './testing';

// The search and the export at a past date (roadmap 6.5, ADR 0057): the field "As of", kept in the address.

const AT = '2026-06-01T08:00:00.000Z';
const PAST: SearchQuery = { v: 1, class: 'server', at: AT };

const FIELDS: FilterField[] = [
  { field: 'name', label: 'Name', kind: 'text', data_type: null, operators: ['eq', 'contains', 'is_set'], values: null, sortable: true },
  { field: 'organization', label: 'Organization', kind: 'org', data_type: null, operators: ['eq', 'in', 'is_set'], values: null, sortable: true },
  { field: 'last_seen_at', label: 'Last seen', kind: 'timestamp', data_type: null, operators: ['lt', 'is_set'], values: null, sortable: true },
];

const MODEL: Metamodel = {
  version: 1,
  classes: [
    { code: 'ci', label: 'Configuration item', parent: null, attributes: [], deprecated: false, depth: 0, description: null, is_abstract: true, items: 0 },
    { code: 'server', label: 'Server', parent: 'ci', attributes: [], deprecated: false, depth: 1, description: null, is_abstract: false, items: 0 },
  ],
  rel_types: [],
  rel_rules: [],
};

const NAMES: Names = {
  classLabel: (code) => (code === 'server' ? 'Server' : code),
  field: () => undefined,
  link: () => undefined,
  role: (code) => code,
  party: () => 'Team X',
  organization: () => 'Finance',
};

describe('the time of a search at a past date', () => {
  it('reads `at` as the API does: a date alone is the end of that day in UTC, no offset is UTC', () => {
    expect(atDate('2026-06-01')?.toISOString()).toBe('2026-06-01T23:59:59.999Z');
    expect(atDate('2026-06-01T08:00')?.toISOString()).toBe('2026-06-01T08:00:00.000Z');
    expect(atDate('2026-06-01 08:00:00+02')?.toISOString()).toBe('2026-06-01T06:00:00.000Z');
    expect(atDate('2026-06-01T08:00:00+0200')?.toISOString()).toBe('2026-06-01T06:00:00.000Z');
    expect(atDate('2026-06-01T08:00:00-05:00')?.toISOString()).toBe('2026-06-01T13:00:00.000Z');
    expect(atDate('not a date')).toBeNull();
    expect(atOfInput(localInput(AT))).toBe(AT);
    expect(asOfWords('not a date')).toBe('not a date');
  });

  it('keeps `at` in the query, the address and the sentence', () => {
    const state = emptyState();
    state.cls = 'server';
    state.at = AT;
    expect(toQuery(state)).toEqual(PAST);
    expect(fromQuery(PAST).at).toBe(AT);
    expect(fromQuery({ v: 1 }).at).toBe('');
    expect(toQuery(emptyState()).at).toBeUndefined();
    expect(fromAddress(toAddress(PAST))).toEqual(PAST);
    expect(() => fromAddress(JSON.stringify({ v: 1, at: 20260601 }))).toThrow();
    expect(() => fromAddress(JSON.stringify({ v: 1, at: 'x'.repeat(41) }))).toThrow();
    expect(sentence(state, NAMES)).toBe(`Items of the class Server, as they were on ${asOfWords(AT)}.`);
  });

  it('puts an error of the engine on `at` next to the field', () => {
    expect(placeError('at: must be a date', new Map())).toEqual({ key: null, top: 'at', message: 'Must be a date.' });
  });
});

class FakeSearch implements Partial<SearchApi> {
  searches: [SearchQuery, number, number][] = [];
  checks: SearchQuery[] = [];
  result: QueryCheck = { valid: true, errors: [] };
  page: SearchPage = {
    total: 1,
    limit: 50,
    offset: 0,
    columns: ['name', 'organization'],
    items: [{ id: 'c-1', cells: { name: 'srv-a', organization: { id: 'o-1', name: 'Infrastructure' } } }],
  };

  search(query: SearchQuery, limit: number, offset: number): Promise<SearchPage> {
    this.searches.push([query, limit, offset]);
    return Promise.resolve(this.page);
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

async function open(query: SearchQuery | null) {
  const fake = new FakeSearch();
  TestBed.configureTestingModule({ providers: [...providers(new Api()), { provide: SearchApi, useValue: fake }] });
  const url = query ? `/search?query=${encodeURIComponent(toAddress(query))}` : '/search';
  const harness = await RouterTestingHarness.create(url);
  await settled(harness.fixture);
  return { harness, fake, el: harness.routeNativeElement as HTMLElement };
}

describe('Search page as of a date', () => {
  it('opens a search at a date from its address: the field, the line above the results and links to the item then', async () => {
    const { el, fake } = await open(PAST);
    expect(fake.searches).toEqual([[PAST, 50, 0]]);
    // The field holds the time in local time (a browser may leave out seconds of 0).
    expect(new Date((el.querySelector('#s-at') as HTMLInputElement).value).getTime()).toBe(new Date(AT).getTime());
    const line = el.querySelector('#s-as-of')?.textContent ?? '';
    expect(line).toContain('The CMDB as it was on');
    expect(line).toContain('June 2026');
    expect(el.querySelector('#s-sentence')?.textContent).toContain('as they were on');
    expect(decodeURIComponent(el.querySelector('tbody a')?.getAttribute('href') ?? '')).toBe(`/cis/c-1/at?at=${AT}`);
  });

  it('goes back to today with one button, and keeps the rest of the search', async () => {
    const { el, fake, harness } = await open(PAST);
    const back = [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Back to today') as HTMLButtonElement;
    back.click();
    await settled(harness.fixture);
    expect(fake.searches.at(-1)?.[0]).toEqual({ v: 1, class: 'server' });
    expect(el.querySelector('#s-as-of')).toBeNull();
    expect((el.querySelector('#s-at') as HTMLInputElement).value).toBe('');
    expect(el.querySelector('tbody a')?.getAttribute('href')).toBe('/cis/c-1');
  });

  it('searches as of the date of the field, and does not offer "last seen" as a column then', async () => {
    const { el, fake, harness } = await open(null);
    const input = el.querySelector('#s-at') as HTMLInputElement;
    input.value = localInput(AT);
    input.dispatchEvent(new Event('change'));
    (el.querySelector('form[role="search"] button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(fake.checks.at(-1)).toEqual({ v: 1, at: AT });
    expect(fake.searches.at(-1)?.[0]).toEqual({ v: 1, at: AT });
    (el.querySelector('[aria-controls="s-columns"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    const choices = [...el.querySelectorAll('#s-add-column option')].map((o) => o.getAttribute('value'));
    expect(choices).not.toContain('last_seen_at');
  });

  it('shows a refusal of the engine on `at` under the field', async () => {
    const { el, fake, harness } = await open(null);
    fake.result = { valid: false, errors: ['at: must be a date (2026-06-01: the end of that day in UTC)'] };
    const input = el.querySelector('#s-at') as HTMLInputElement;
    input.value = localInput(AT);
    input.dispatchEvent(new Event('change'));
    (el.querySelector('form[role="search"] button[type="submit"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(el.querySelector('#s-at-err')?.textContent).toContain('Must be a date');
    expect(input.getAttribute('aria-invalid')).toBe('true');
  });
});
