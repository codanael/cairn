import { Type, computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { AttributeDefinition, LookupList, Manufacturer, Me, MetaAttribute, Metamodel, MetamodelChange, ProductModel, Version } from './api';
import { ApiError } from './api.service';
import { Auth, WRITER_ROLES } from './auth';
import { catalogSaveError, datesProblem, mayChangeCatalog } from './catalog';
import { CiDetail } from './ci-detail';
import { CiForm } from './ci-form';
import { CiList } from './ci-list';
import { DataModel } from './data-model';
import { choicesFor, controlFor, parseField } from './edit';
import { EndOfSupport } from './end-of-support';
import { attributeRows, describeChange, eolStatusOf, eolStatusText, eolText, modelText } from './format';
import { LookupLists } from './lookup-lists';
import { ProductModelForm } from './product-model-form';
import { ProductModels } from './product-models';
import { FakeApi, ci, productModel, providers, settled } from './testing';

/** An Auth stand-in: `null` roles means sign-in off. */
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

async function open<T>(api: FakeApi, url: string, component: Type<T>, roles: string[] | null = null) {
  localStorage.clear();
  TestBed.configureTestingModule({ providers: [...providers(api), { provide: Auth, useValue: fakeAuth(roles) }] });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl(url, component);
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

function type(el: HTMLElement, selector: string, value: string): void {
  const input = el.querySelector(selector) as HTMLInputElement | HTMLSelectElement;
  input.value = value;
  input.dispatchEvent(new Event(input instanceof HTMLSelectElement ? 'change' : 'input'));
}

async function submit(harness: RouterTestingHarness, form: Element | null): Promise<void> {
  form?.dispatchEvent(new Event('submit', { cancelable: true }));
  await settled(harness.fixture);
}

function click(el: HTMLElement, text: string): void {
  const button = Array.from(el.querySelectorAll('button')).find((b) => b.textContent?.trim() === text);
  if (!button) {
    throw new Error(`no button "${text}"`);
  }
  button.click();
}

const OS_FAMILY: AttributeDefinition = {
  code: 'os_family',
  label: 'OS family',
  data_type: 'lookup',
  enum_values: null,
  ref_class: null,
  is_required: false,
  lookup_list: 'os_family',
  lookup_values: [
    { code: 'windows', label: 'Windows', active: true },
    { code: 'aix', label: 'AIX', active: false },
    { code: 'rhel', label: 'RHEL', active: true },
  ],
};

const LISTS: LookupList[] = [
  {
    code: 'os_family',
    label: 'OS family',
    description: null,
    attributes: [{ class: 'server', code: 'os_family', label: 'OS family' }],
    values: [
      { code: 'windows', label: 'Windows', active: true, sort_order: 10 },
      { code: 'aix', label: 'AIX', active: false, sort_order: 30 },
    ],
  },
];

describe('values from a list', () => {
  it('offers the active values, and the current one even when it is inactive', () => {
    expect(controlFor(OS_FAMILY)).toBe('select');
    expect(choicesFor(OS_FAMILY).map((c) => c.value)).toEqual(['windows', 'rhel']);
    const kept = choicesFor(OS_FAMILY, 'aix');
    expect(kept.map((c) => c.value)).toEqual(['windows', 'aix', 'rhel']);
    expect(kept[1].label).toContain('no longer used');
  });

  it('keeps only a code of the list, and shows its label', () => {
    expect(parseField(OS_FAMILY, 'rhel')).toEqual({ ok: true, value: 'rhel' });
    expect(parseField(OS_FAMILY, 'aix')).toEqual({ ok: true, value: 'aix' });
    expect(parseField(OS_FAMILY, 'solaris').ok).toBe(false);
    expect(attributeRows({ os_family: 'rhel' }, [OS_FAMILY])[0].value).toBe('RHEL');
    expect(attributeRows({ os_family: 'gone' }, [OS_FAMILY])[0].value).toBe('gone');
  });
});

describe('end of support in words', () => {
  it('says the status in plain words, with its date', () => {
    expect(eolStatusText('ending_soon')).toBe('Ends soon');
    expect(eolStatusText('ended')).toBe('Ended');
    expect(eolStatusText(null)).toBe('Not known');
    expect(eolText('supported', '2030-01-31')).toBe('Supported (2030-01-31)');
    expect(eolText('unknown', null)).toBe('Not known');
    expect(eolStatusOf('ended')).toBe('ended');
    expect(eolStatusOf('soon')).toBeNull();
  });

  it('names a model with its manufacturer and its version', () => {
    expect(modelText({ manufacturer: 'Dell', name: 'PowerEdge R740', version: '' })).toBe('Dell PowerEdge R740');
    expect(modelText(productModel('m', 'Linux', 'os', { version: '9' }))).toBe('Demo Hardware Linux 9');
  });

  it('shows the names of the models in the history of an item', () => {
    const version: Version = {
      kind: 'ci',
      op: 'U',
      at: '2026-12-01T10:00:00Z',
      diff: { product_model_id: ['m-1', 'm-2'], os_model_id: [null, 'm-3'] },
      refs: { 'm-1': 'Dell R640', 'm-2': 'Dell R740', 'm-3': 'Red Hat RHEL 9' },
    } as unknown as Version;
    const lines = describeChange(version);
    expect(lines).toContain('product model: Dell R640 → Dell R740');
    expect(lines).toContain('operating system: — → Red Hat RHEL 9');
  });

  it('checks the order of the dates as the database does', () => {
    expect(datesProblem('2027-01-01', '2026-01-01', '')).toContain('end of sale');
    expect(datesProblem('', '2027-01-01', '2026-01-01')).toContain('extended support');
    expect(datesProblem('2025-01-01', '2026-01-01', '2027-01-01')).toBeNull();
    expect(datesProblem('', '', '2027-01-01')).toBeNull();
  });

  it('lets administrators and importers change models', () => {
    const auth = (roles: string[] | null) => fakeAuth(roles) as unknown as Auth;
    expect(mayChangeCatalog(auth(null))).toBe(true);
    expect(mayChangeCatalog(auth(['importer']))).toBe(true);
    expect(mayChangeCatalog(auth(['admin']))).toBe(true);
    expect(mayChangeCatalog(auth(['editor']))).toBe(false);
    expect(catalogSaveError(new ApiError(409, 'already exists'), 'The model', 'it exists.')).toBe('The model could not be saved: it exists.');
  });
});

describe('product model of an item', () => {
  it('offers the models of the kinds the class allows, and sends the one chosen', async () => {
    const api = new FakeApi();
    api.productModelList = [productModel('hw', 'DS-740', 'hardware'), productModel('os', 'Demo Linux', 'os', { version: '9' })];
    api.kindsByClass = { server: { product_model: ['hardware'], os_model: ['os'] } };
    const { harness, el } = await open(api, '/cis/new?class=server', CiForm);
    const choices = (id: string) => Array.from(el.querySelectorAll(`${id} option`)).map((o) => o.textContent?.trim());
    expect(choices('#f-product_model')).toEqual(['Not set', 'Demo Hardware DS-740']);
    expect(choices('#f-os_model')).toEqual(['Not set', 'Demo Hardware Demo Linux 9']);
    type(el, '#f-name', 'web01');
    type(el, '#f-product_model', 'hw');
    type(el, '#f-os_model', 'os');
    await submit(harness, el.querySelector('form'));
    expect(api.writes[0][1]).toEqual(expect.objectContaining({ product_model_id: 'hw', os_model_id: 'os' }));
  });

  it('keeps the model of the item and the one chosen when the models arrive late', async () => {
    const api = new FakeApi();
    const hw = productModel('hw', 'DS-740', 'hardware');
    const other = productModel('hw2', 'DS-940', 'hardware');
    api.kindsByClass = { server: { product_model: ['hardware'], os_model: [] } };
    const ref = { id: 'hw', manufacturer: 'Demo Hardware', name: 'DS-740', version: '', kind: 'hardware' as const, end_of_support: null, end_of_extended_support: null, eol_status: 'unknown' as const };
    api.ci = { ...ci('7', 'web01', 'server'), product_model: ref, os_model: null };
    let arrive: (list: ProductModel[]) => void = () => undefined;
    api.productModels = () => new Promise<ProductModel[]>((resolve) => (arrive = resolve));
    const { harness, el } = await open(api, '/cis/7/edit', CiForm);
    const select = () => el.querySelector('#f-product_model') as HTMLSelectElement;
    // Before the list comes, the field offers the model of the item, chosen.
    expect(select().value).toBe('hw');
    arrive([other, hw]);
    await settled(harness.fixture);
    expect(select().value).toBe('hw');
    expect(Array.from(select().options).map((o) => o.value)).toEqual(['', 'hw2', 'hw']);
    type(el, '#f-product_model', 'hw2');
    await settled(harness.fixture);
    type(el, '#f-name', 'web02');
    await settled(harness.fixture);
    expect(select().value).toBe('hw2');
    await submit(harness, el.querySelector('form'));
    expect(api.writes[0][2]).toEqual(expect.objectContaining({ product_model_id: 'hw2' }));
  });

  it('hides the fields when the class allows no model', async () => {
    const api = new FakeApi();
    api.productModelList = [productModel('hw', 'DS-740', 'hardware')];
    const { el } = await open(api, '/cis/new?class=application', CiForm);
    expect(el.querySelector('#f-product_model')).toBeNull();
    expect(el.querySelector('#f-os_model')).toBeNull();
  });

  it('loads the product models only for a class that takes one', async () => {
    const api = new FakeApi();
    api.productModelList = [productModel('hw', 'DS-740', 'hardware')];
    api.kindsByClass = { server: { product_model: ['hardware'], os_model: [] } };
    const { harness, el } = await open(api, '/cis/new?class=application', CiForm);
    expect(api.modelQueries).toEqual([]);
    type(el, '#f-class', 'server');
    await settled(harness.fixture);
    expect(api.modelQueries).toHaveLength(1);
    expect(el.querySelector('#f-product_model')).not.toBeNull();
  });

  it('removes a model with null and sends nothing for an unchanged field', async () => {
    const api = new FakeApi();
    const hw = productModel('hw', 'DS-740', 'hardware');
    api.productModelList = [hw];
    api.kindsByClass = { server: { product_model: ['hardware'], os_model: ['os'] } };
    const ref = { id: 'hw', manufacturer: 'Demo Hardware', name: 'DS-740', version: '', kind: 'hardware' as const, end_of_support: null, end_of_extended_support: null, eol_status: 'unknown' as const };
    api.ci = { ...ci('7', 'web01', 'server'), product_model: ref, os_model: null };
    const { harness, el } = await open(api, '/cis/7/edit', CiForm);
    expect((el.querySelector('#f-product_model') as HTMLSelectElement).value).toBe('hw');
    type(el, '#f-name', 'web02');
    type(el, '#f-product_model', '');
    await submit(harness, el.querySelector('form'));
    // The OS was not set and is still not set: not sent.
    expect(api.writes[0][2]).toEqual({ name: 'web02', product_model_id: null, row_version: 1 });
  });

  it('shows the models and the end of support on the item; only an ended support in colour', async () => {
    const api = new FakeApi();
    const ref = { id: 'hw', manufacturer: 'Demo Hardware', name: 'DS-640', version: '', kind: 'hardware' as const, end_of_support: '2026-01-31', end_of_extended_support: null, eol_status: 'ended' as const };
    api.ci = { ...ci('7', 'web01', 'server'), product_model: ref, os_model: null, end_of_support: '2026-01-31', eol_status: 'ended' };
    const { el } = await open(api, '/cis/7', CiDetail);
    const text = el.textContent ?? '';
    expect(text).toContain('Demo Hardware DS-640');
    const eol = el.querySelector('#eol-status');
    expect(eol?.textContent?.trim()).toBe('Ended (2026-01-31)');
    expect(eol?.classList).toContain('eol-ended');
    expect(el.querySelector('a[href="/?product_model=hw"]')).not.toBeNull();
  });

  it('shows a support that ends soon as plain text', async () => {
    const api = new FakeApi();
    const ref = { id: 'os', manufacturer: 'Demo Software', name: 'Demo Linux', version: '8', kind: 'os' as const, end_of_support: '2027-03-01', end_of_extended_support: null, eol_status: 'ending_soon' as const };
    api.ci = { ...ci('7', 'web01', 'server'), product_model: null, os_model: ref, end_of_support: '2027-03-01', eol_status: 'ending_soon' };
    const { el } = await open(api, '/cis/7', CiDetail);
    const eol = el.querySelector('#eol-status');
    expect(eol?.textContent?.trim()).toBe('Ends soon (2027-03-01)');
    expect(eol?.classList).not.toContain('eol-ended');
  });
});

describe('end of support in the list of items', () => {
  it('filters on the status and shows the column', async () => {
    const api = new FakeApi();
    api.page = {
      items: [{ ...ci('1', 'srv-db', 'server'), end_of_support: '2026-01-31', eol_status: 'ended' }],
      total: 1,
      limit: 50,
      offset: 0,
    };
    const { el } = await open(api, '/?eol_status=ended', CiList);
    expect(api.lastQuery).toEqual(expect.objectContaining({ eol_status: ['ended'] }));
    const headers = Array.from(el.querySelectorAll('thead th')).map((h) => h.textContent?.trim());
    expect(headers).toContain('End of support');
    const cell = el.querySelector('td.eol-ended');
    expect(cell?.textContent?.trim()).toBe('Ended (2026-01-31)');
  });

  it('shows the model filter with its name and a way to clear it', async () => {
    const api = new FakeApi();
    api.productModelList = [productModel('hw', 'DS-740', 'hardware')];
    const { harness, el } = await open(api, '/?product_model=hw', CiList);
    expect(api.lastQuery).toEqual(expect.objectContaining({ product_model: 'hw' }));
    expect(el.querySelector('#model-filter')?.textContent).toContain('Demo Hardware DS-740');
    click(el, 'Show all items');
    await settled(harness.fixture);
    expect(TestBed.inject(Router).url).toBe('/');
    expect(el.querySelector('#model-filter')).toBeNull();
  });

  it('hides the column when no item has a known end of support', async () => {
    const api = new FakeApi();
    api.page = { items: [ci('1', 'app', 'application')], total: 1, limit: 50, offset: 0 };
    const { el } = await open(api, '/', CiList);
    const headers = Array.from(el.querySelectorAll('thead th')).map((h) => h.textContent?.trim());
    expect(headers).not.toContain('End of support');
  });
});

describe('Lists page', () => {
  it('shows each list with its values and the attributes that use it', async () => {
    const api = new FakeApi();
    api.lookupListAnswer = LISTS;
    const { el } = await open(api, '/lists', LookupLists, ['reader']);
    const text = el.textContent ?? '';
    expect(text).toContain('OS family');
    expect(text).toContain('Windows');
    expect(text).toContain('No (inactive)');
    expect(el.querySelector('a[href="/data-model?tab=attributes&class=server"]')).not.toBeNull();
    // Not an administrator: nothing to change.
    expect(Array.from(el.querySelectorAll('button')).map((b) => b.textContent?.trim())).not.toContain('Add a list');
  });

  it('lets an administrator add a value and make one inactive', async () => {
    const api = new FakeApi();
    api.lookupListAnswer = LISTS;
    const { harness, el } = await open(api, '/lists', LookupLists, ['admin']);
    click(el, 'Add a value to OS family');
    harness.fixture.detectChanges();
    type(el, '#v-code', 'rhel');
    type(el, '#v-label', 'RHEL');
    type(el, '#v-order', '20');
    await submit(harness, el.querySelector('form[aria-label="Add a value to OS family"]'));
    expect(api.writes[0]).toEqual(['createLookupValue', 'os_family', { code: 'rhel', label: 'RHEL', sort_order: 20 }, { actor: '', reason: '', ticket: '' }]);
    expect(el.textContent).toContain('The value is added.');

    (el.querySelector('button[aria-label="Change Windows"]') as HTMLButtonElement).click();
    harness.fixture.detectChanges();
    const active = el.querySelector('#e-active') as HTMLInputElement;
    active.checked = false;
    active.dispatchEvent(new Event('change'));
    await submit(harness, el.querySelector('form[aria-label="Change a value of OS family"]'));
    expect(api.writes[1]).toEqual(['updateLookupValue', 'os_family', 'windows', { label: 'Windows', sort_order: 10, active: false }, { actor: '', reason: '', ticket: '' }]);
  });

  it('checks the code of a value before sending it', async () => {
    const api = new FakeApi();
    api.lookupListAnswer = LISTS;
    const { harness, el } = await open(api, '/lists', LookupLists, ['admin']);
    click(el, 'Add a value to OS family');
    harness.fixture.detectChanges();
    type(el, '#v-code', 'Red Hat');
    type(el, '#v-label', 'RHEL');
    await submit(harness, el.querySelector('form[aria-label="Add a value to OS family"]'));
    expect(api.writes).toEqual([]);
    expect(el.querySelector('[role=alert]')?.textContent).toContain('Give a code');
  });
});

describe('Product models page', () => {
  it('lists the models with their end of support and a link to their items', async () => {
    const api = new FakeApi();
    api.productModelList = [
      productModel('a', 'DS-640', 'hardware', { end_of_support: '2026-01-31', eol_status: 'ended', items: 3 }),
      productModel('b', 'DS-840', 'hardware', { end_of_support: '2031-01-31', eol_status: 'supported' }),
    ];
    api.manufacturerList = [{ id: 'mf-1', name: 'Demo Hardware', notes: null, row_version: 1, models: 2 }];
    api.ruleList = [{ class: 'server', class_label: 'Server', field: 'product_model', kind: 'hardware' }];
    const { el } = await open(api, '/product-models', ProductModels, ['reader']);
    const rows = Array.from(el.querySelectorAll('tbody tr')).map((r) => r.textContent?.replace(/\s+/g, ' ').trim());
    expect(rows[0]).toContain('DS-640');
    expect(rows[0]).toContain('Ended (2026-01-31)');
    expect(el.querySelector('a[href="/?product_model=a"]')?.textContent?.trim()).toBe('3 items');
    expect(el.querySelectorAll('td.eol-ended').length).toBe(1);
    expect(el.textContent).toContain('Which items may have which models');
    // A reader: no form, no link to change a model.
    expect(el.querySelector('a[href="/product-models/new"]')).toBeNull();
    expect(el.querySelector('#add-manufacturer')).toBeNull();
  });

  it('searches by status of support', async () => {
    const api = new FakeApi();
    const { harness, el } = await open(api, '/product-models', ProductModels);
    const selects = el.querySelectorAll('.filters select');
    const eol = selects[selects.length - 1] as HTMLSelectElement;
    eol.value = 'ending_soon';
    eol.dispatchEvent(new Event('change'));
    await settled(harness.fixture);
    expect(api.modelQueries.at(-1)).toEqual({ eol_status: ['ending_soon'] });
  });

  it('lets an importer add a manufacturer', async () => {
    const api = new FakeApi();
    const { harness, el } = await open(api, '/product-models', ProductModels, ['importer']);
    expect(el.querySelector('a[href="/product-models/new"]')).not.toBeNull();
    // Rules are for administrators only.
    expect(el.querySelector('#add-rule')).toBeNull();
    click(el, 'Add a manufacturer');
    harness.fixture.detectChanges();
    type(el, '#m-name', 'Fujitsu');
    await submit(harness, el.querySelector('form[aria-label="Add a manufacturer"]'));
    expect(api.writes[0]).toEqual(['createManufacturer', { name: 'Fujitsu' }, { actor: '', reason: '', ticket: '' }]);
  });
});

describe('Product model form', () => {
  it('creates a model with its dates', async () => {
    const api = new FakeApi();
    api.manufacturerList = [{ id: 'mf-1', name: 'Demo Hardware', notes: null, row_version: 1, models: 0 }];
    const { harness, el } = await open(api, '/product-models/new', ProductModelForm);
    type(el, '#p-manufacturer', 'mf-1');
    type(el, '#p-name', 'DS-940');
    type(el, '#p-kind', 'appliance');
    type(el, '#p-end_of_support', '2032-06-30');
    await submit(harness, el.querySelector('form'));
    expect(api.writes[0][1]).toEqual({
      manufacturer_id: 'mf-1',
      name: 'DS-940',
      version: '',
      kind: 'appliance',
      end_of_sale: null,
      end_of_support: '2032-06-30',
      end_of_extended_support: null,
      notes: null,
    });
    expect(TestBed.inject(Router).url).toBe('/product-models');
  });

  it('refuses dates in the wrong order', async () => {
    const api = new FakeApi();
    api.manufacturerList = [{ id: 'mf-1', name: 'Demo Hardware', notes: null, row_version: 1, models: 0 }];
    const { harness, el } = await open(api, '/product-models/new', ProductModelForm);
    type(el, '#p-manufacturer', 'mf-1');
    type(el, '#p-name', 'DS-940');
    type(el, '#p-end_of_sale', '2033-01-01');
    type(el, '#p-end_of_support', '2032-06-30');
    await submit(harness, el.querySelector('form'));
    expect(api.writes).toEqual([]);
    expect(el.textContent).toContain('The end of sale must not be after the end of support.');
  });

  it('changes only what changed, with the version it read; the kind cannot change', async () => {
    const api = new FakeApi();
    api.manufacturerList = [{ id: 'mf-1', name: 'Demo Hardware', notes: null, row_version: 1, models: 1 }];
    api.productModelList = [productModel('m-1', 'DS-740', 'hardware', { end_of_support: '2027-03-01', row_version: 4, items: 2 })];
    const { harness, el } = await open(api, '/product-models/m-1/edit', ProductModelForm);
    expect(el.querySelector('#p-kind')).toBeNull();
    expect(el.textContent).toContain('Hardware');
    expect(el.querySelector('a[href="/?product_model=m-1"]')?.textContent).toContain('2 items use this model');
    type(el, '#p-end_of_support', '2028-03-01');
    await submit(harness, el.querySelector('form'));
    expect(api.writes[0]).toEqual(['updateProductModel', 'm-1', { end_of_support: '2028-03-01', row_version: 4 }, { actor: '', reason: '', ticket: '' }]);
  });

  it('shows the manufacturer field only once the manufacturers are there, and keeps the choice after a refused save', async () => {
    const api = new FakeApi();
    let arrive: (list: Manufacturer[]) => void = () => undefined;
    api.manufacturers = () => new Promise<Manufacturer[]>((resolve) => (arrive = resolve));
    const { harness, el } = await open(api, '/product-models/new', ProductModelForm);
    // Nothing to pick while the list loads: a choice cannot be made on a field that is replaced later.
    expect(el.querySelector('#p-manufacturer')).toBeNull();
    expect(el.textContent).toContain('Loading…');
    arrive([
      { id: 'mf-1', name: 'Demo Hardware', notes: null, row_version: 1, models: 0 },
      { id: 'mf-2', name: 'Demo Software', notes: null, row_version: 1, models: 0 },
    ]);
    await settled(harness.fixture);
    const select = el.querySelector('#p-manufacturer') as HTMLSelectElement;
    type(el, '#p-manufacturer', 'mf-2');
    await settled(harness.fixture);
    // No name: the save is refused and the form is drawn again with its errors; the manufacturer stays chosen.
    await submit(harness, el.querySelector('form'));
    expect(el.textContent).toContain('Some fields need a fix before saving.');
    expect(el.querySelector('#e-p-manufacturer')).toBeNull();
    expect(select.value).toBe('mf-2');
    expect(select.selectedOptions[0].textContent?.trim()).toBe('Demo Software');
    type(el, '#p-name', 'DS-940');
    await submit(harness, el.querySelector('form'));
    expect(api.writes[0][1]).toEqual(expect.objectContaining({ manufacturer_id: 'mf-2', name: 'DS-940' }));
  });

  it('sends readers back to the list', async () => {
    const api = new FakeApi();
    localStorage.clear();
    TestBed.configureTestingModule({ providers: [...providers(api), { provide: Auth, useValue: fakeAuth(['reader']) }] });
    const harness = await RouterTestingHarness.create();
    await harness.navigateByUrl('/product-models/new');
    expect(TestBed.inject(Router).url).toBe('/product-models');
  });
});

describe('End of support report', () => {
  it('lists the items, the earliest first, with their models', async () => {
    const api = new FakeApi();
    const ref = { id: 'hw', manufacturer: 'Demo Hardware', name: 'DS-640', version: '', kind: 'hardware' as const, end_of_support: '2026-01-31', end_of_extended_support: null, eol_status: 'ended' as const };
    api.eosReport = {
      items: [
        {
          ci: { id: '7', name: 'srv-db', class: 'server' },
          criticality: 'high',
          lifecycle: 'active',
          organization_id: null,
          organization_name: null,
          end_of_support: '2026-01-31',
          eol_status: 'ended',
          product_model: ref,
          os_model: null,
        },
      ],
      total: 1,
      limit: 200,
      offset: 0,
      within_days: 180,
    };
    const { harness, el } = await open(api, '/end-of-support', EndOfSupport);
    expect(el.querySelector('tbody a[href="/cis/7"]')?.textContent).toBe('srv-db');
    expect(el.querySelector('td.eol-ended')?.textContent?.trim()).toBe('Ended (2026-01-31)');
    expect(el.textContent).toContain('Demo Hardware DS-640');
    type(el, '.filters select', '30');
    await settled(harness.fixture);
    expect(api.writes.at(-1)).toEqual(['endOfSupport', 30]);
  });
});

describe('lookup attributes on the data model page', () => {
  class ModelApi extends FakeApi {
    metamodel(): Promise<Metamodel> {
      const tier: MetaAttribute = { code: 'tier', label: 'Tier', data_type: 'lookup', lookup_list: 'tier', enum_values: null, ref_class: null, is_required: false, help_text: null };
      const server = { code: 'server', label: 'Server', parent: null, description: null, is_abstract: false, deprecated: false, depth: 0, items: 0, attributes: [tier] };
      return Promise.resolve({ version: 1, classes: [server], rel_types: [], rel_rules: [] });
    }
    metamodelHistory(): Promise<MetamodelChange[]> {
      return Promise.resolve([]);
    }
  }

  it('names the list by its label', async () => {
    const api = new ModelApi();
    api.lookupListAnswer = [{ code: 'tier', label: 'Service tier', description: null, values: [], attributes: [] }];
    const { el } = await open(api, '/data-model?class=server&tab=attributes', DataModel);
    expect(el.textContent).toContain('Value from a list (Service tier)');
  });
});
