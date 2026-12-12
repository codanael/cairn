import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { AttributeDefinition, BulkChanges, BulkUpdated, FilterField, Metamodel, QueryCheck, SearchPage, SearchQuery, UpdatePreview } from './api';
import { ApiError, Change } from './api.service';
import { BULK_STATE, BulkTarget } from './bulk-api';
import { BulkChoice, changesOf, lockText, updateErrorText, valueText } from './bulk-update';
import { BulkUpdateApi } from './bulk-update-api';
import { SearchApi } from './search-api';
import { FakeApi, providers, settled } from './testing';

const A = '019aaaaa-0000-7000-8000-00000000000a';
const B = '019aaaaa-0000-7000-8000-00000000000b';

function preview(over: Partial<UpdatePreview> = {}): UpdatePreview {
  return {
    count: 2,
    token: '0123456789abcdef0123456789abcdef',
    missing_count: 0,
    missing: [],
    classes: [{ class: 'server', label: 'Server', count: 2 }],
    changed_count: 2,
    unchanged_count: 0,
    fields: [{ field: 'lifecycle', label: 'Lifecycle', count: 2 }],
    items: [
      { id: A, name: 'srv-a', class: 'server', changes: [{ field: 'lifecycle', label: 'Lifecycle', from: 'Active', to: 'Maintenance' }] },
      {
        id: B,
        name: 'srv-b',
        class: 'server',
        changes: [
          { field: 'lifecycle', label: 'Lifecycle', from: 'Active', to: 'Maintenance' },
          { field: 'criticality', label: 'Criticality', from: null, to: 'high' },
        ],
      },
    ],
    refused_count: 0,
    refused: [],
    locks: { items: 2, sourced: 1 },
    ...over,
  };
}

class FakeBulk implements Partial<BulkUpdateApi> {
  previews: [BulkTarget, BulkChanges][] = [];
  applies: [BulkTarget, BulkChanges, UpdatePreview, Change][] = [];
  answer: UpdatePreview | ApiError = preview();
  applied: BulkUpdated | ApiError = { updated: 2, unchanged: 0, change_set_id: 9 };

  preview(target: BulkTarget, changes: BulkChanges): Promise<UpdatePreview> {
    this.previews.push([target, changes]);
    return this.answer instanceof ApiError ? Promise.reject(this.answer) : Promise.resolve(this.answer);
  }
  apply(target: BulkTarget, changes: BulkChanges, p: UpdatePreview, change: Change): Promise<BulkUpdated> {
    this.applies.push([target, changes, p, change]);
    return this.applied instanceof ApiError ? Promise.reject(this.applied) : Promise.resolve(this.applied);
  }
}

const CPU: AttributeDefinition = { code: 'cpu_count', label: 'CPU count', data_type: 'int', is_required: false } as AttributeDefinition;

async function open(bulk: FakeBulk, state?: unknown, api = new FakeApi()) {
  TestBed.configureTestingModule({ providers: [...providers(api), { provide: BulkUpdateApi, useValue: bulk }] });
  const harness = await RouterTestingHarness.create();
  if (state) {
    await TestBed.inject(Router).navigateByUrl('/bulk/update', { state: state as Record<string, unknown> });
  } else {
    await harness.navigateByUrl('/bulk/update');
  }
  await settled(harness.fixture);
  return { el: harness.routeNativeElement as HTMLElement, harness };
}

function check(el: HTMLElement, id: string): void {
  const box = el.querySelector(`#${id}`) as HTMLInputElement | null;
  expect(box).not.toBeNull();
  box?.click();
}

function choose(el: HTMLElement, id: string, value: string): void {
  const select = el.querySelector(`#${id}`) as HTMLSelectElement;
  select.value = value;
  select.dispatchEvent(new Event('change'));
}

function buttonByText(el: HTMLElement, text: string): HTMLButtonElement {
  const found = [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === text);
  expect(found).toBeDefined();
  return found as HTMLButtonElement;
}

function choice(over: Partial<BulkChoice> = {}): BulkChoice {
  return { on: {}, lifecycle: '', organization: '', criticality: '', product_model: '', os_model: '', attrs: {}, ...over };
}

describe('Change items: the words', () => {
  it('sends only the fields ticked; an empty value empties the field', () => {
    expect(changesOf(choice({ on: { lifecycle: true, criticality: true }, lifecycle: 'retired' }), [])).toEqual({
      changes: { lifecycle: 'retired', criticality: null },
      errors: {},
    });
    expect(changesOf(choice({ attrs: { cpu_count: '8' } }), [CPU]).changes).toEqual({ attrs: { cpu_count: 8 } });
    expect(changesOf(choice({ attrs: { cpu_count: '' } }), [CPU]).changes).toEqual({ attrs: { cpu_count: null } });
  });

  it('says what is missing or wrong before anything is sent', () => {
    expect(changesOf(choice(), []).errors).toEqual({ form: 'Choose at least one field to change.' });
    expect(changesOf(choice({ on: { lifecycle: true } }), []).errors['lifecycle']).toBe('Choose a lifecycle.');
    expect(changesOf(choice({ attrs: { cpu_count: 'many' } }), [CPU]).errors['cpu_count']).toContain('whole number');
    const required = { ...CPU, is_required: true };
    expect(changesOf(choice({ attrs: { cpu_count: '' } }), [required]).errors['cpu_count']).toContain('cannot be emptied');
  });

  it('warns about the lock against the sources', () => {
    expect(lockText(preview())).toBe(
      'This change locks these fields against the sources on 2 items: a change by hand wins, so the next sync no longer changes them. On 1 item, a source gives one of these fields today.',
    );
    expect(lockText(preview({ locks: { items: 0, sourced: 0 } }))).toBeNull();
    expect(valueText('criticality', 'high')).toBe('High');
    expect(valueText('lifecycle', null)).toBe('Not set');
  });

  it('says why nothing was changed', () => {
    expect(updateErrorText(409, '', 'change')).toContain('changed since the preview');
    expect(updateErrorText(409, 'the value "x" is already used by srv-c', 'change')).toBe('Nothing was changed: the value "x" is already used by srv-c.');
    expect(updateErrorText(403, 'your roles do not allow changing items of class Server', 'change')).toBe(
      'Nothing was changed: your roles do not allow changing items of class Server.',
    );
    expect(updateErrorText(null, '', 'change')).toContain('cannot be reached');
  });
});

describe('Change items: the page', () => {
  it('previews the ticked items with the fields chosen, asks for a reason and changes them in one call', async () => {
    const bulk = new FakeBulk();
    const { el, harness } = await open(bulk, { [BULK_STATE]: { ids: [A, B] } });
    expect(el.querySelector('#bulk-chosen')?.textContent).toContain('The 2 items you ticked');
    check(el, 'bulk-on-lifecycle');
    await settled(harness.fixture);
    choose(el, 'bulk-lifecycle', 'active');
    check(el, 'bulk-on-criticality');
    await settled(harness.fixture);
    choose(el, 'bulk-criticality', 'high');
    buttonByText(el, 'Preview').click();
    await settled(harness.fixture);
    expect(bulk.previews).toEqual([[{ ids: [A, B] }, { lifecycle: 'active', criticality: 'high' }]]);
    expect(el.querySelector('#bulk-count')?.textContent).toContain('2 items will change.');
    expect(el.querySelector('#bulk-fields')?.textContent).toContain('Lifecycle: 2 items');
    expect(el.querySelector('#bulk-locks')?.textContent).toContain('locks these fields against the sources on 2 items');
    const table = el.querySelector('#bulk-items') as HTMLTableElement;
    expect(table.textContent).toContain('srv-b');
    expect(table.textContent).toContain('Not set');
    expect(table.textContent).toContain('Maintenance');

    buttonByText(el, 'Continue').click();
    await settled(harness.fixture);
    const submit = el.querySelector('#bulk-update') as HTMLButtonElement;
    expect(submit.textContent?.trim()).toBe('Change 2 items');
    submit.click();
    await settled(harness.fixture);
    expect(bulk.applies).toEqual([]);
    expect(el.querySelector('#bulk-reason-err')?.textContent).toContain('Say why');
    const reason = el.querySelector('#bulk-reason') as HTMLInputElement;
    reason.value = 'maintenance window';
    reason.dispatchEvent(new Event('input'));
    submit.click();
    await settled(harness.fixture);
    expect(bulk.applies.length).toBe(1);
    expect(bulk.applies[0][1]).toEqual({ lifecycle: 'active', criticality: 'high' });
    expect(bulk.applies[0][2].token).toBe(preview().token);
    expect(bulk.applies[0][3].reason).toBe('maintenance window');
    expect(el.querySelector('#bulk-done')?.textContent).toContain('2 items changed.');
  });

  it('offers the attributes of the class of the search, and names the refused items', async () => {
    const bulk = new FakeBulk();
    bulk.answer = preview({ refused_count: 1, refused: [{ id: B, name: 'srv-b', class: 'server', reason: 'the field "CPU count" is managed by the source vCenter: it cannot be changed by hand' }] });
    const api = new FakeApi();
    api.attrDefs = [CPU];
    const query: SearchQuery = { v: 1, class: 'server' };
    const { el, harness } = await open(bulk, { [BULK_STATE]: { query } }, api);
    expect((el.querySelector('#bulk-class') as HTMLSelectElement).value).toBe('server');
    check(el, 'bulk-on-a-cpu_count');
    await settled(harness.fixture);
    const input = el.querySelector('#bulk-a-cpu_count') as HTMLInputElement;
    input.value = '16';
    input.dispatchEvent(new Event('input'));
    buttonByText(el, 'Preview').click();
    await settled(harness.fixture);
    expect(bulk.previews).toEqual([[{ query }, { attrs: { cpu_count: 16 } }]]);
    expect(el.querySelector('#bulk-refused')?.textContent).toContain('srv-b: the field "CPU count" is managed by the source vCenter');
    expect(buttonByText(el, 'Continue').disabled).toBe(true);
  });

  it('does not send a form without a change', async () => {
    const bulk = new FakeBulk();
    const { el, harness } = await open(bulk, { [BULK_STATE]: { ids: [A] } });
    buttonByText(el, 'Preview').click();
    await settled(harness.fixture);
    expect(bulk.previews).toEqual([]);
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('Choose at least one field to change.');
  });

  it('previews again when the items changed before the change', async () => {
    const bulk = new FakeBulk();
    const { el, harness } = await open(bulk, { [BULK_STATE]: { ids: [A, B] } });
    check(el, 'bulk-on-criticality');
    await settled(harness.fixture);
    buttonByText(el, 'Preview').click();
    await settled(harness.fixture);
    buttonByText(el, 'Continue').click();
    await settled(harness.fixture);
    const reason = el.querySelector('#bulk-reason') as HTMLInputElement;
    reason.value = 'clean up';
    reason.dispatchEvent(new Event('input'));
    bulk.applied = new ApiError(409, 'the items changed since the preview: preview again');
    bulk.answer = preview({ count: 1, changed_count: 1 });
    (el.querySelector('#bulk-update') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(bulk.previews.length).toBe(2);
    expect(el.querySelector('#bulk-count')?.textContent).toContain('1 item will change.');
    expect(el.textContent).toContain('The items changed since the preview. Nothing was changed.');
  });

  it('keeps the reason of a failed new preview after a changed set', async () => {
    const bulk = new FakeBulk();
    const { el, harness } = await open(bulk, { [BULK_STATE]: { ids: [A, B] } });
    check(el, 'bulk-on-criticality');
    await settled(harness.fixture);
    buttonByText(el, 'Preview').click();
    await settled(harness.fixture);
    buttonByText(el, 'Continue').click();
    await settled(harness.fixture);
    const reason = el.querySelector('#bulk-reason') as HTMLInputElement;
    reason.value = 'clean up';
    reason.dispatchEvent(new Event('input'));
    bulk.applied = new ApiError(409, 'the items changed since the preview: preview again');
    bulk.answer = new ApiError(422, 'a change takes 2,000 items at most');
    (el.querySelector('#bulk-update') as HTMLButtonElement).click();
    await settled(harness.fixture);
    const alert = el.querySelector('[role="alert"]')?.textContent ?? '';
    expect(alert).toContain('Nothing was changed.');
    expect(alert).toContain('This change cannot be previewed: a change takes 2,000 items at most.');
  });
});

class FakeSearch implements Partial<SearchApi> {
  page: SearchPage = {
    total: 2,
    limit: 50,
    offset: 0,
    columns: ['name'],
    items: [
      { id: A, cells: { name: 'srv-a' } },
      { id: B, cells: { name: 'srv-b' } },
    ],
  };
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
    return Promise.resolve({ version: 1, classes: [], rel_types: [], rel_rules: [] } as unknown as Metamodel);
  }
}

describe('Search page: change the results', () => {
  it('opens "Change items" with the ticked items, or with every result', async () => {
    TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: SearchApi, useValue: new FakeSearch() }] });
    const harness = await RouterTestingHarness.create('/search');
    await settled(harness.fixture);
    const el = harness.routeNativeElement as HTMLElement;
    const go = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);

    expect((el.querySelector('#s-change-ticked') as HTMLButtonElement).disabled).toBe(true);
    (el.querySelector('input[aria-label="Tick srv-a"]') as HTMLInputElement).click();
    await settled(harness.fixture);
    (el.querySelector('#s-change-ticked') as HTMLButtonElement).click();
    expect(go).toHaveBeenLastCalledWith(['/bulk/update'], { state: { [BULK_STATE]: { ids: [A] } } });
    (el.querySelector('#s-change-all') as HTMLButtonElement).click();
    expect(go).toHaveBeenLastCalledWith(['/bulk/update'], { state: { [BULK_STATE]: { query: { v: 1 } } } });
  });
});
