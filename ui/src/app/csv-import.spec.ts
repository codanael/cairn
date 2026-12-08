import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { ImportResult } from './api';
import { ApiError } from './api.service';
import { CsvImport, readText } from './csv-import';
import { FakeApi, providers, settled } from './testing';

async function open(api: FakeApi) {
  localStorage.clear();
  TestBed.configureTestingModule({ providers: providers(api) });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl('/import', CsvImport);
  await settled(harness.fixture);
  const el = harness.routeNativeElement as HTMLElement;
  return { harness, el };
}

async function pick(harness: RouterTestingHarness, el: HTMLElement, csv: string | Uint8Array): Promise<void> {
  const input = el.querySelector('#i-file') as HTMLInputElement;
  const file = new File([typeof csv === 'string' ? csv : (csv as Uint8Array<ArrayBuffer>)], 'items.csv', { type: 'text/csv' });
  Object.defineProperty(input, 'files', { value: { length: 1, item: () => file, 0: file }, configurable: true });
  input.dispatchEvent(new Event('change'));
  await new Promise((r) => setTimeout(r, 10));
  await settled(harness.fixture);
}

async function submit(harness: RouterTestingHarness, el: HTMLElement): Promise<void> {
  el.querySelector('form')?.dispatchEvent(new Event('submit', { cancelable: true }));
  await settled(harness.fixture);
}

const clean: ImportResult = {
  applied: false,
  total: 2,
  created: 1,
  updated: 1,
  unchanged: 0,
  errors: 0,
  rows: [
    { line: 2, action: 'create', id: null, item: 'server web01', messages: [] },
    { line: 3, action: 'update', id: '5', item: 'server web02', messages: [] },
  ],
};

describe('CSV import', () => {
  it('checks the file first, then imports it with the change details', async () => {
    const api = new FakeApi();
    const { harness, el } = await open(api);
    await pick(harness, el, 'class,name\nserver,web01\n');
    api.importAnswer = clean;
    await submit(harness, el);
    expect(api.imports[0]).toEqual(['cis', 'class,name\nserver,web01\n', false, expect.anything()]);
    expect(el.textContent).toContain('2 rows: 1 new, 1 changed, 0 without change. Nothing is imported yet.');
    const reason = el.querySelector('#i-reason') as HTMLInputElement;
    reason.value = 'first load';
    reason.dispatchEvent(new Event('input'));
    api.importAnswer = { ...clean, applied: true, rows: [{ ...clean.rows[0], id: '9' }, clean.rows[1]] };
    expect(el.querySelector('button[type=submit]')?.textContent).toContain('Import 2 rows');
    await submit(harness, el);
    expect(api.imports[1]).toEqual(['cis', expect.any(String), true, expect.objectContaining({ reason: 'first load' })]);
    expect(el.querySelector('h2')?.textContent).toBe('Imported');
    expect(el.querySelector('a[href="/cis/9"]')?.textContent).toBe('server web01');
  });

  it('lists the errors first and never offers to import a file with errors', async () => {
    const api = new FakeApi();
    const { harness, el } = await open(api);
    await pick(harness, el, 'class,name\nserver,web01\nrouter,r1\n');
    api.importAnswer = {
      ...clean,
      created: 1,
      updated: 0,
      errors: 1,
      rows: [
        { line: 2, action: 'create', id: null, item: 'server web01', messages: [] },
        { line: 3, action: 'error', id: null, item: 'router r1', messages: ['unknown class "router"'] },
      ],
    };
    await submit(harness, el);
    const first = el.querySelector('tbody tr');
    expect(first?.textContent).toContain('unknown class "router"');
    expect(el.textContent).toContain('Nothing was imported');
    expect(el.querySelector('button[type=submit]')?.textContent).toContain('Check the file');
  });

  it('sends relationships to the relationship import and explains a file that cannot be read', async () => {
    const api = new FakeApi();
    const { harness, el } = await open(api);
    const radio = el.querySelector('input[value=relationships]') as HTMLInputElement;
    radio.checked = true;
    radio.dispatchEvent(new Event('change'));
    await settled(harness.fixture);
    expect(el.textContent).toContain('source_class');
    await pick(harness, el, 'oops');
    api.importAnswer = new ApiError(422, 'the header needs the columns: source_class');
    await submit(harness, el);
    expect(api.imports[0][0]).toBe('relationships');
    expect(el.querySelector('[role=alert]')?.textContent).toContain('the header needs the columns: source_class');
  });

  it('asks for a file before checking', async () => {
    const api = new FakeApi();
    const { harness, el } = await open(api);
    await submit(harness, el);
    expect(api.imports).toEqual([]);
    expect(el.textContent).toContain('Choose a file first.');
  });

  it('refuses a file that is not UTF-8 instead of changing its characters', async () => {
    const api = new FakeApi();
    const { harness, el } = await open(api);
    await pick(harness, el, new Uint8Array([0x63, 0x61, 0x66, 0xe9])); // "café" in Windows-1252
    await submit(harness, el);
    expect(api.imports).toEqual([]);
    expect(el.querySelector('[role=alert]')?.textContent).toContain('not UTF-8');
  });

  it('reads UTF-8 with or without a byte order mark', async () => {
    expect(await readText(new Blob(['\ufeffclass,name\nserver,café\n']))).toBe('class,name\nserver,café\n');
  });

  it('says "1 row" for a single row', async () => {
    const api = new FakeApi();
    const { harness, el } = await open(api);
    await pick(harness, el, 'class,name\nserver,web01\n');
    api.importAnswer = { ...clean, total: 1, updated: 0, rows: [clean.rows[0]] };
    await submit(harness, el);
    expect(el.querySelector('button[type=submit]')?.textContent?.trim()).toBe('Import 1 row');
  });
});
