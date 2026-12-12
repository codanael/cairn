import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { BulkDeleted, DeletePreview, FilterField, Metamodel, QueryCheck, SearchPage, SearchQuery } from './api';
import { ApiError, Change } from './api.service';
import { BULK_MAX, BULK_STATE, BulkApi, BulkTarget } from './bulk-api';
import { bulkErrorText, chosenOf, idsOf } from './bulk-delete';
import { effectLines, impactText } from './delete-preview';
import { SearchApi } from './search-api';
import { FakeApi, providers, settled } from './testing';

const A = '019aaaaa-0000-7000-8000-00000000000a';
const B = '019aaaaa-0000-7000-8000-00000000000b';

function preview(over: Partial<DeletePreview> = {}): DeletePreview {
  return {
    count: 2,
    token: '0123456789abcdef0123456789abcdef',
    missing_count: 0,
    missing: [],
    classes: [{ class: 'application', label: 'Application', count: 2 }],
    items: [
      { id: A, name: 'app-a', class: 'application' },
      { id: B, name: 'app-b', class: 'application' },
    ],
    refused_count: 0,
    refused: [],
    relationships: {
      total: 3,
      within: 1,
      groups: [{ rel_type: 'runs_on', direction: 'outgoing', label: 'runs on', count: 2, items: [{ id: 'h1', name: 'host-1', class: 'server' }] }],
    },
    impact: { items: 4, hidden: 1, highest_criticality: 'high' },
    effects: [
      { code: 'contacts', label: 'Contacts', count: 3 },
      { code: 'identifiers', label: 'Identifiers', count: 0 },
    ],
    read_isolated: true,
    ...over,
  };
}

class FakeBulk implements Partial<BulkApi> {
  previews: BulkTarget[] = [];
  applies: [BulkTarget, DeletePreview, Change][] = [];
  answer: DeletePreview | ApiError = preview();
  applied: BulkDeleted | ApiError = { deleted: 2, change_set_id: 9 };

  preview(target: BulkTarget): Promise<DeletePreview> {
    this.previews.push(target);
    return this.answer instanceof ApiError ? Promise.reject(this.answer) : Promise.resolve(this.answer);
  }
  apply(target: BulkTarget, p: DeletePreview, change: Change): Promise<BulkDeleted> {
    this.applies.push([target, p, change]);
    return this.applied instanceof ApiError ? Promise.reject(this.applied) : Promise.resolve(this.applied);
  }
  ciPreview(): Promise<DeletePreview> {
    return this.answer instanceof ApiError ? Promise.reject(this.answer) : Promise.resolve(this.answer);
  }
}

async function open(bulk: FakeBulk, url = '/bulk/delete', state?: unknown) {
  TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: BulkApi, useValue: bulk }] });
  const harness = await RouterTestingHarness.create();
  if (state) {
    await TestBed.inject(Router).navigateByUrl(url, { state: state as Record<string, unknown> });
  } else {
    await harness.navigateByUrl(url);
  }
  await settled(harness.fixture);
  return { el: harness.routeNativeElement as HTMLElement, harness };
}

function click(el: HTMLElement, selector: string): void {
  const button = el.querySelector(selector) as HTMLButtonElement | null;
  expect(button).not.toBeNull();
  button?.click();
}

function buttonByText(el: HTMLElement, text: string): HTMLButtonElement {
  const found = [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === text);
  expect(found).toBeDefined();
  return found as HTMLButtonElement;
}

describe('Delete items: the words', () => {
  it('reads ids from pasted text, each once', () => {
    expect(idsOf(`${A}\n ${B.toUpperCase()}, ${A}\nnot an id`)).toEqual([A, B]);
    expect(idsOf('')).toEqual([]);
  });

  it('reads the items chosen on the search page from the history state, and nothing else', () => {
    expect(chosenOf({ [BULK_STATE]: { ids: [A] } })).toEqual({ ids: [A] });
    expect(chosenOf({ [BULK_STATE]: { query: { v: 1 } } })).toEqual({ query: { v: 1 } });
    expect(chosenOf({ [BULK_STATE]: { ids: [] } })).toBeNull();
    expect(chosenOf({ [BULK_STATE]: { ids: [1] } })).toBeNull();
    expect(chosenOf({ navigationId: 1 })).toBeNull();
    expect(chosenOf(null)).toBeNull();
  });

  it('says what depends on the items and what else goes', () => {
    expect(impactText(preview())).toBe('4 items (the most critical: high) and 1 item of organizations you cannot see depend on them.');
    expect(impactText(preview({ count: 1, impact: { items: 1, hidden: 0, highest_criticality: null } }))).toBe('1 item depends on it.');
    expect(impactText(preview({ impact: { items: 0, hidden: 2, highest_criticality: null } }))).toBe('2 items of organizations you cannot see depend on them.');
    expect(impactText(preview({ impact: { items: 0, hidden: 0, highest_criticality: null } }))).toBeNull();
    expect(effectLines(preview())).toEqual(['Contacts: 3']);
  });

  it('says why nothing was deleted', () => {
    expect(bulkErrorText(409, '', 'delete')).toContain('changed since the preview');
    expect(bulkErrorText(403, 'your roles do not allow deleting items of class Server', 'delete')).toBe(
      'Nothing was deleted: your roles do not allow deleting items of class Server.',
    );
    expect(bulkErrorText(422, 'the search finds more than 2,000 items: add a condition', 'preview')).toContain('more than 2,000');
    expect(bulkErrorText(null, '', 'delete')).toContain('cannot be reached');
  });
});

describe('Delete items: the page', () => {
  it('previews pasted ids, asks for a reason and deletes them all in one call', async () => {
    const bulk = new FakeBulk();
    const { el, harness } = await open(bulk);
    const area = el.querySelector('#bulk-ids') as HTMLTextAreaElement;
    area.value = `${A}\n${B}`;
    area.dispatchEvent(new Event('input'));
    click(el, 'button[type="submit"]');
    await settled(harness.fixture);
    expect(bulk.previews).toEqual([{ ids: [A, B] }]);
    expect(el.querySelector('#bulk-count')?.textContent).toContain('2 items will be deleted.');
    expect(el.querySelector('#bulk-items')?.textContent).toContain('app-b');
    expect(el.querySelector('#delete-rels')?.textContent).toContain('runs on (2)');
    expect(el.querySelector('#delete-rels')?.textContent).toContain('1 between two of these items');
    expect(el.textContent).toContain('Relationships to items you cannot see are deleted too');
    expect(el.querySelector('#delete-impact')?.textContent).toContain('4 items');
    expect(el.querySelector('#delete-effects')?.textContent).toContain('Contacts: 3');

    buttonByText(el, 'Continue').click();
    await settled(harness.fixture);
    const submit = el.querySelector('#bulk-delete') as HTMLButtonElement;
    expect(submit.textContent?.trim()).toBe('Delete 2 items');
    submit.click();
    await settled(harness.fixture);
    expect(bulk.applies).toEqual([]);
    expect(el.querySelector('#bulk-reason-err')?.textContent).toContain('Say why');

    const reason = el.querySelector('#bulk-reason') as HTMLInputElement;
    reason.value = 'retired';
    reason.dispatchEvent(new Event('input'));
    submit.click();
    await settled(harness.fixture);
    expect(bulk.applies.length).toBe(1);
    expect(bulk.applies[0][0]).toEqual({ ids: [A, B] });
    expect(bulk.applies[0][1].token).toBe(preview().token);
    expect(bulk.applies[0][2].reason).toBe('retired');
    expect(el.querySelector('#bulk-done')?.textContent).toContain('2 items deleted.');
  });

  it('names the items that may not be deleted and does not go on', async () => {
    const bulk = new FakeBulk();
    bulk.answer = preview({ refused_count: 1, refused: [{ id: B, name: 'app-b', class: 'server', reason: 'your roles do not allow deleting items of class Server' }] });
    const { el, harness } = await open(bulk, '/bulk/delete', { [BULK_STATE]: { ids: [A, B] } });
    expect(el.querySelector('#bulk-chosen')?.textContent).toContain('The 2 items you ticked');
    click(el, 'button[type="submit"]');
    await settled(harness.fixture);
    expect(el.querySelector('#delete-refused')?.textContent).toContain('app-b: your roles do not allow deleting items of class Server');
    expect(buttonByText(el, 'Continue').disabled).toBe(true);
  });

  it('refuses more ticked items than one call takes, instead of cutting the list', async () => {
    const bulk = new FakeBulk();
    const ids = Array.from({ length: BULK_MAX + 1 }, (_, i) => `00000000-0000-4000-8000-${String(i).padStart(12, '0')}`);
    expect(chosenOf({ [BULK_STATE]: { ids } })).toEqual({ ids });
    const { el, harness } = await open(bulk, '/bulk/delete', { [BULK_STATE]: { ids } });
    click(el, 'button[type="submit"]');
    await settled(harness.fixture);
    expect(bulk.previews).toEqual([]);
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('you ticked 2,001');
  });

  it('previews again when the items changed before the delete', async () => {
    const bulk = new FakeBulk();
    const query: SearchQuery = { v: 1, class: 'application' };
    const { el, harness } = await open(bulk, '/bulk/delete', { [BULK_STATE]: { query } });
    expect(el.querySelector('#bulk-chosen')?.textContent).toContain('Every result of');
    click(el, 'button[type="submit"]');
    await settled(harness.fixture);
    buttonByText(el, 'Continue').click();
    await settled(harness.fixture);
    const reason = el.querySelector('#bulk-reason') as HTMLInputElement;
    reason.value = 'clean up';
    reason.dispatchEvent(new Event('input'));
    bulk.applied = new ApiError(409, 'the items changed since the preview: preview again');
    bulk.answer = preview({ count: 3 });
    click(el, '#bulk-delete');
    await settled(harness.fixture);
    expect(bulk.previews).toEqual([{ query }, { query }]);
    expect(el.querySelector('#bulk-count')?.textContent).toContain('3 items will be deleted.');
    expect(el.textContent).toContain('The items changed since the preview. Nothing was deleted.');
  });

  it('says what is wrong with a preview the server refuses', async () => {
    const bulk = new FakeBulk();
    bulk.answer = new ApiError(422, 'the search finds more than 2,000 items: add a condition');
    const { el, harness } = await open(bulk, '/bulk/delete', { [BULK_STATE]: { query: { v: 1 } } });
    click(el, 'button[type="submit"]');
    await settled(harness.fixture);
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('more than 2,000 items');
  });
});

class FakeSearch implements Partial<SearchApi> {
  page: SearchPage = {
    total: 2,
    limit: 50,
    offset: 0,
    columns: ['name'],
    items: [
      { id: A, cells: { name: 'app-a' } },
      { id: B, cells: { name: 'app-b' } },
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

describe('Search page: delete the results', () => {
  it('ticks items and opens "Delete items" with them, or with every result', async () => {
    TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: SearchApi, useValue: new FakeSearch() }] });
    const harness = await RouterTestingHarness.create('/search');
    await settled(harness.fixture);
    const el = harness.routeNativeElement as HTMLElement;
    const router = TestBed.inject(Router);
    const go = vi.spyOn(router, 'navigate').mockResolvedValue(true);

    expect((el.querySelector('#s-delete-ticked') as HTMLButtonElement).disabled).toBe(true);
    const box = el.querySelector('input[aria-label="Tick app-b"]') as HTMLInputElement;
    box.click();
    await settled(harness.fixture);
    click(el, '#s-delete-ticked');
    expect(go).toHaveBeenLastCalledWith(['/bulk/delete'], { state: { [BULK_STATE]: { ids: [B] } } });

    (el.querySelector('#s-tick-page') as HTMLInputElement).click();
    await settled(harness.fixture);
    expect(el.querySelector('#s-delete-ticked')?.textContent).toContain('(2)');

    click(el, '#s-delete-all');
    expect(go).toHaveBeenLastCalledWith(['/bulk/delete'], { state: { [BULK_STATE]: { query: { v: 1 } } } });
  });
});

describe('Item page: delete', () => {
  it('shows what the delete does before the user confirms', async () => {
    const bulk = new FakeBulk();
    bulk.answer = preview({ count: 1, relationships: { total: 0, within: 0, groups: [] }, impact: { items: 1, hidden: 0, highest_criticality: 'critical' } });
    const { el, harness } = await open(bulk, '/cis/1');
    click(el, '#delete-ci');
    await settled(harness.fixture);
    await settled(harness.fixture);
    expect(el.querySelector('#del-title')?.textContent).toContain('Delete');
    expect(el.querySelector('#delete-rels')?.textContent).toContain('None.');
    expect(el.querySelector('#delete-impact')?.textContent).toBe('1 item depends on it (the most critical: critical).');
    expect(el.textContent).toContain('Deleted items');
  });
});
