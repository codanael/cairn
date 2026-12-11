import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { FilterField, Metamodel, QueryCheck, SearchPage, SearchQuery } from './api';
import { client } from './api/client.gen';
import { ApiError } from './api.service';
import { ExportOptions, ExportedFile, SearchApi } from './search-api';
import { toAddress } from './search-query';
import { FakeApi, providers, settled } from './testing';

const QUERY: SearchQuery = { v: 1, class: 'server', columns: ['name', 'organization'], sort: [{ field: 'name', dir: 'desc' }] };

class FakeSearch implements Partial<SearchApi> {
  exports: [SearchQuery, ExportOptions][] = [];
  answer: ExportedFile | ApiError = { blob: new Blob(['name\r\n']), name: 'cairn-server-2026-12-11.csv' };
  page: SearchPage = { total: 1, limit: 50, offset: 0, columns: ['name'], items: [{ id: 'c-1', cells: { name: 'demo-srv-db-01' } }] };

  search(): Promise<SearchPage> {
    return Promise.resolve(this.page);
  }
  check(): Promise<QueryCheck> {
    return Promise.resolve({ valid: true, errors: [] });
  }
  fields(): Promise<FilterField[]> {
    return Promise.resolve([]);
  }
  metamodel(): Promise<Metamodel> {
    return Promise.resolve({ version: 1, classes: [], rel_types: [], rel_rules: [] });
  }
  exportFile(query: SearchQuery, options: ExportOptions): Promise<ExportedFile> {
    this.exports.push([query, options]);
    return this.answer instanceof ApiError ? Promise.reject(this.answer) : Promise.resolve(this.answer);
  }
}

class Api extends FakeApi {
  organizationTree() {
    return Promise.resolve([]);
  }
}

async function open(fake = new FakeSearch()) {
  TestBed.configureTestingModule({ providers: [...providers(new Api()), { provide: SearchApi, useValue: fake }] });
  const harness = await RouterTestingHarness.create(`/search?query=${encodeURIComponent(toAddress(QUERY))}`);
  await settled(harness.fixture);
  return { harness, fake, el: harness.routeNativeElement as HTMLElement };
}

function button(el: HTMLElement, text: string): HTMLButtonElement {
  const found = [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === text);
  if (!found) {
    throw new Error(`no button ${text}`);
  }
  return found;
}

function radio(el: HTMLElement, name: string, value: string): HTMLInputElement {
  return el.querySelector(`input[name="${name}"][value="${value}"]`) as HTMLInputElement;
}

describe('the export panel of the search screen', () => {
  let saved: string[];
  beforeEach(() => {
    saved = [];
    URL.createObjectURL = vi.fn(() => 'blob:cairn/1');
    URL.revokeObjectURL = vi.fn();
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      saved.push(`${this.download} ${this.href}`);
    });
  });
  afterEach(() => vi.restoreAllMocks());

  it('opens on a click and downloads the search that ran, with the options chosen', async () => {
    const { el, fake, harness } = await open();
    expect(el.querySelector('#s-export')).toBeNull();
    const toggle = button(el, 'Export');
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    toggle.click();
    await settled(harness.fixture);
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    const panel = el.querySelector('#s-export') as HTMLFormElement;
    expect(panel.getAttribute('aria-label')).toBe('Export the items');
    expect(radio(el, 's-format', 'csv').checked).toBe(true);
    expect(radio(el, 's-headers', 'codes').checked).toBe(true);
    expect(panel.textContent).toContain('Codes, to import the file again');
    // CSV with semicolons and labels.
    radio(el, 's-separator', 'semicolon').click();
    radio(el, 's-headers', 'labels').click();
    button(el, 'Download').click();
    await settled(harness.fixture);
    expect(fake.exports).toEqual([[QUERY, { format: 'csv', headers: 'labels', separator: 'semicolon' }]]);
    expect(saved).toEqual(['cairn-server-2026-12-11.csv blob:cairn/1']);
    expect(el.querySelector('#s-export [role="status"]')?.textContent?.trim()).toBe('Downloaded cairn-server-2026-12-11.csv.');
    // Excel has no separator.
    radio(el, 's-format', 'xlsx').click();
    await settled(harness.fixture);
    expect(radio(el, 's-separator', 'comma')).toBeNull();
    fake.answer = { blob: new Blob(['x']), name: 'cairn-server-2026-12-11.xlsx' };
    button(el, 'Download').click();
    await settled(harness.fixture);
    expect(fake.exports[1]).toEqual([QUERY, { format: 'xlsx', headers: 'labels' }]);
    expect(saved[1]).toBe('cairn-server-2026-12-11.xlsx blob:cairn/1');
  });

  it('says why a file could not be made', async () => {
    const fake = new FakeSearch();
    const { el, harness } = await open(fake);
    button(el, 'Export').click();
    await settled(harness.fixture);
    fake.answer = new ApiError(422, 'the search finds more than 100,000 items: add a condition to export it');
    button(el, 'Download').click();
    await settled(harness.fixture);
    expect(el.querySelector('#s-export [role="alert"]')?.textContent).toContain('more than 100,000 items');
    fake.answer = new ApiError(429, '2 exports run already: try again in a moment');
    button(el, 'Download').click();
    await settled(harness.fixture);
    expect(el.querySelector('#s-export [role="alert"]')?.textContent?.trim()).toBe('Other exports are running. Try again in a moment.');
    fake.answer = new ApiError(null, 'The server cannot be reached.');
    button(el, 'Download').click();
    await settled(harness.fixture);
    expect(el.querySelector('#s-export [role="alert"]')?.textContent).toContain('the server cannot be reached');
    expect(saved).toEqual([]);
  });
});

describe('SearchApi.exportFile', () => {
  beforeEach(() => client.setConfig({ baseUrl: 'http://cairn.test' }));
  afterEach(() => {
    client.setConfig({ baseUrl: '' });
    vi.restoreAllMocks();
  });

  it('posts the query with the options and gives the file with the name the server sends', async () => {
    const fetch = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response('name\r\nsrv\r\n', {
        status: 200,
        headers: { 'Content-Type': 'text/csv; charset=utf-8', 'Content-Disposition': 'attachment; filename="cairn-server-2026-12-11.csv"' },
      }),
    );
    const file = await new SearchApi().exportFile(QUERY, { format: 'csv', separator: 'semicolon', headers: 'codes' });
    const request = fetch.mock.calls[0][0] as Request;
    expect(request.method).toBe('POST');
    expect(request.url).toBe('http://cairn.test/exports/cis?format=csv&separator=semicolon&headers=codes');
    expect(request.headers.get('Content-Type')).toBe('application/json');
    expect(await request.json()).toEqual({ query: QUERY });
    expect(file.name).toBe('cairn-server-2026-12-11.csv');
    expect(await file.blob.text()).toBe('name\r\nsrv\r\n');
  });

  it('throws the detail of a refusal', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ detail: 'class: there is no class with this code' }), {
        status: 422,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    await expect(new SearchApi().exportFile(QUERY, { format: 'xlsx' })).rejects.toMatchObject({
      status: 422,
      message: 'class: there is no class with this code',
    });
  });
});
