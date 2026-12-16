import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { ClassLifecycleTransitions, DeletedCiPage, LifecycleState, LifecycleTransition, LifecycleTransitions, Metamodel, RestoreResult, Version } from './api';
import { ApiError, Change, DeletedQuery } from './api.service';
import { restoreErrorText } from './ci-restore'; // changed in the review of U13: moved with the restore dialog to its own chunk
import { CiDetail } from './ci-detail';
import { CiForm } from './ci-form';
import { CiList } from './ci-list';
import { describeMetaChange } from './data-model-logic';
import { DeletedItems } from './deleted-items';
import { describeChange } from './format';
import { effectiveRules, ruleLines } from './lifecycle-rules';
import { FakeApi, ci, openForms, providers, settled } from './testing';

const STATES: LifecycleState[] = [
  { code: 'planned', label: 'Planned', is_operational: false, is_obsolete: false },
  { code: 'in_stock', label: 'In stock', is_operational: false, is_obsolete: false },
  { code: 'active', label: 'Active', is_operational: true, is_obsolete: false },
  { code: 'retired', label: 'Retired', is_operational: false, is_obsolete: true },
];

/** FakeApi with the calls of lifecycle rules, deleted items and restore (ADR 0027). */
class LifecycleApi extends FakeApi {
  override states = STATES;
  deleted: DeletedCiPage = { items: [], total: 0, limit: 50, offset: 0 };
  deletedQuery: DeletedQuery | null = null;
  restoreAnswer: RestoreResult | ApiError = { id: '1', relationships_restored: 0, relationships_not_restored: [] };
  restoreCalls: [string, Change][] = [];
  classRules: ClassLifecycleTransitions = { class: 'server', defined_on: null, transitions: [] };
  allRules: LifecycleTransitions[] = [];
  setCalls: [string, LifecycleTransition[]][] = [];

  deletedCis(query: DeletedQuery): Promise<DeletedCiPage> {
    this.deletedQuery = query;
    return Promise.resolve(this.deleted);
  }
  restoreCi(id: string, change: Change): Promise<RestoreResult> {
    this.restoreCalls.push([id, change]);
    const answer = this.restoreAnswer;
    if (!(answer instanceof ApiError)) {
      this.ci = { ...ci(id, 'old-app', 'application') };
    }
    return answer instanceof ApiError ? Promise.reject(answer) : Promise.resolve(answer);
  }
  classLifecycleTransitions(): Promise<ClassLifecycleTransitions> {
    return Promise.resolve(this.classRules);
  }
  lifecycleTransitions(): Promise<LifecycleTransitions[]> {
    return Promise.resolve(this.allRules);
  }
  setLifecycleTransitions(code: string, transitions: LifecycleTransition[]): Promise<LifecycleTransitions> {
    this.setCalls.push([code, transitions]);
    this.allRules = [{ class: code, class_label: code, transitions }];
    return Promise.resolve(this.allRules[0]);
  }
}

async function open(api: FakeApi, url: string, component?: unknown) {
  TestBed.configureTestingModule({ providers: providers(api) });
  const harness = await RouterTestingHarness.create();
  if (component) {
    await harness.navigateByUrl(url, component as never);
  } else {
    await harness.navigateByUrl(url);
  }
  await settled(harness.fixture);
  return harness;
}

function text(el: Element | null): string {
  return (el?.textContent ?? '').replace(/\s+/g, ' ').trim();
}

describe('retired items in the list', () => {
  it('leaves them out by default and shows them on demand', async () => {
    const api = new LifecycleApi();
    const harness = await open(api, '/', CiList);
    expect((api.lastQuery as { include_obsolete?: boolean }).include_obsolete).toBeUndefined();
    const el = harness.routeNativeElement as HTMLElement;
    const box = Array.from(el.querySelectorAll('label.check')).find((l) => text(l) === 'Show retired items')?.querySelector('input') as HTMLInputElement;
    expect(box.checked).toBe(false);
    box.checked = true;
    box.dispatchEvent(new Event('change'));
    await settled(harness.fixture);
    expect(api.lastQuery).toEqual(expect.objectContaining({ include_obsolete: true }));
  });

  it('keeps the choice in the URL and links to the deleted items', async () => {
    const api = new LifecycleApi();
    const harness = await open(api, '/?retired=show', CiList);
    expect(api.lastQuery).toEqual(expect.objectContaining({ include_obsolete: true }));
    const link = Array.from((harness.routeNativeElement as HTMLElement).querySelectorAll('a')).find((a) => text(a) === 'Deleted items');
    expect(link?.getAttribute('href')).toBe('/deleted');
  });
});

describe('retired items in the relationship picker', () => {
  it('leaves them out by default and offers them on demand, so a link to a retired item stays possible', async () => {
    const api = new LifecycleApi();
    api.ci = ci('1', 'srv-new', 'server');
    api.rules = [
      { rel_type: 'connected_to', direction: 'outgoing', label: 'connected to', other_class: 'server', other_class_label: 'Server', max_targets: null },
    ];
    const item = (id: string, name: string, lifecycle: string) => ({ id, class: 'server', name, lifecycle, created_at: '', updated_at: '' });
    api.page = { items: [item('7', 'srv-live', 'active')], total: 1, limit: 50, offset: 0 };
    const harness = await open(api, '/cis/1', CiDetail);
    const el = harness.routeNativeElement as HTMLElement;
    // Changed for UX plan U12: the form stays closed until its button is clicked.
    await openForms(el, harness.fixture);
    const type = el.querySelector('#r-type') as HTMLSelectElement;
    type.value = '0';
    type.dispatchEvent(new Event('change'));
    await settled(harness.fixture);
    expect((api.lastQuery as { include_obsolete?: boolean }).include_obsolete).toBeUndefined();
    const box = el.querySelector('#r-retired') as HTMLInputElement;
    expect(text(box.closest('label'))).toBe('Show retired items');
    expect(box.checked).toBe(false);

    api.page = { items: [item('7', 'srv-live', 'active'), item('8', 'srv-old', 'retired')], total: 2, limit: 50, offset: 0 };
    box.checked = true;
    box.dispatchEvent(new Event('change'));
    await settled(harness.fixture);
    expect(api.lastQuery).toEqual(expect.objectContaining({ class: 'server', include_obsolete: true }));
    const offered = Array.from(el.querySelectorAll('input[name=r-other]')).map((r) => text(r.closest('label')));
    expect(offered).toEqual(['srv-live · Server · Active', 'srv-old · Server · Retired']);
    const radio = el.querySelector('input[name=r-other][value="8"]') as HTMLInputElement;
    radio.checked = true;
    radio.dispatchEvent(new Event('change'));
    await settled(harness.fixture);
    el.querySelector('app-rel-add form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(api.writes[0]).toEqual(['createRelationship', { rel_type: 'connected_to', source_id: '1', target_id: '8' }, expect.anything()]);
  });
});

describe('deleted items page', () => {
  it('lists the deleted items with who deleted them and why, and passes the filters', async () => {
    const api = new LifecycleApi();
    api.deleted = {
      items: [
        {
          id: 'd1',
          class: 'application',
          name: 'old-app',
          lifecycle: 'active',
          organization_id: 'o1',
          organization_name: 'IT department',
          deleted_at: '2026-12-05T10:00:00Z',
          deleted_by: 'lena',
          reason: 'moved to the cloud',
        },
      ],
      total: 1,
      limit: 50,
      offset: 0,
    };
    const harness = await open(api, '/deleted?q=old&class=application', DeletedItems);
    const el = harness.routeNativeElement as HTMLElement;
    expect(text(el.querySelector('h1'))).toBe('Deleted items');
    expect(api.deletedQuery).toEqual({ q: 'old', class: 'application', limit: 50, offset: 0 });
    const row = text(el.querySelector('#deleted-items tbody tr'));
    for (const part of ['old-app', 'Application', 'IT department', '2026-12-05', 'lena', 'moved to the cloud']) {
      expect(row).toContain(part);
    }
    expect(el.querySelector('#deleted-items tbody a')?.getAttribute('href')).toBe('/cis/d1');
  });

  it('says when nothing is deleted', async () => {
    const el = (await open(new LifecycleApi(), '/deleted', DeletedItems)).routeNativeElement as HTMLElement;
    expect(text(el)).toContain('No deleted items match.');
  });
});

describe('restore on the page of a deleted item', () => {
  it('asks, restores, and lists the relationships the rules refuse now', async () => {
    const api = new LifecycleApi();
    api.ci = { ...ci('1', 'old-app', 'application'), deleted_at: '2026-12-03T10:00:00Z' };
    api.rules = [{ rel_type: 'runs_on', direction: 'outgoing', label: 'runs on', max_targets: 1, other_class: 'host', other_class_label: 'Host' }];
    api.restoreAnswer = {
      id: '1',
      relationships_restored: 1,
      relationships_not_restored: [
        { id: 'r1', rel_type: 'runs_on', direction: 'outgoing', ci: { id: 's1', name: 'esx-1', class: 'server' }, reason: 'runs_on allows at most 1 target(s) per application CI' },
      ],
    };
    const harness = await open(api, '/cis/1');
    const el = harness.routeNativeElement as HTMLElement;
    expect(el.querySelector('#delete-ci')).toBeNull();
    (el.querySelector('#restore-ci') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(text(el.querySelector('#restore-title'))).toBe('Restore old-app?');
    el.querySelector('form.confirm')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(api.restoreCalls.map((c) => c[0])).toEqual(['1']);
    const result = text(el.querySelector('#restore-result'));
    expect(result).toContain('The item is restored.');
    expect(result).toContain('runs on esx-1: runs_on allows at most 1 target(s)');
    expect(el.querySelector('#restore-ci')).toBeNull();
  });

  it('shows why a restore is refused', async () => {
    const api = new LifecycleApi();
    api.ci = { ...ci('1', 'old-app', 'application'), deleted_at: '2026-12-03T10:00:00Z' };
    api.restoreAnswer = new ApiError(409, 'Name "old-app" is already used by the item "new-app"');
    const harness = await open(api, '/cis/1');
    const el = harness.routeNativeElement as HTMLElement;
    (el.querySelector('#restore-ci') as HTMLButtonElement).click();
    await settled(harness.fixture);
    el.querySelector('form.confirm')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(text(el.querySelector('form.confirm [role=alert]'))).toContain('could not be restored: Name "old-app" is already used by the item "new-app"');
  });

  it('words each refusal', () => {
    expect(restoreErrorText(409, 'the item is not deleted')).toBe('The item is not deleted any more. Open it again to see it.');
    expect(restoreErrorText(403, 'your roles do not allow deleting items of class Server')).toBe(
      'The item could not be restored: your roles do not allow deleting items of class Server.',
    );
    expect(restoreErrorText(null, '')).toContain('could not be restored: the server cannot be reached');
  });

  it('shows a restore in the history', () => {
    const version: Version = {
      kind: 'ci',
      entity_id: '1',
      version: 3,
      op: 'U',
      at: '2026-12-05T10:00:00Z',
      rel_type: null,
      diff: { deleted_at: ['2026-12-04T10:00:00Z', null] },
      refs: {},
      change_set: { id: 3, actor: 'lena', reason: null, ticket_ref: null, request_id: null },
    };
    expect(describeChange(version)[0]).toBe('Restored: CI');
    expect(describeChange({ ...version, diff: { name: ['a', 'b'] } })[0]).toBe('Changed: CI');
  });
});

describe('lifecycle choices in the form', () => {
  it('offers only the state of the item and the states its rules allow', async () => {
    const api = new LifecycleApi();
    api.ci = { ...ci('1', 'srv-1', 'server'), lifecycle: 'planned' };
    api.classRules = { class: 'server', defined_on: 'host', transitions: [{ from: 'planned', to: 'in_stock' }, { from: 'in_stock', to: 'active' }] };
    const harness = await open(api, '/cis/1/edit', CiForm);
    await settled(harness.fixture);
    const el = harness.routeNativeElement as HTMLElement;
    const options = Array.from(el.querySelectorAll('#f-lifecycle option')).map((o) => text(o));
    expect(options).toEqual(['Planned', 'In stock']);
  });

  it('offers every state without rules', async () => {
    const api = new LifecycleApi();
    api.ci = { ...ci('1', 'srv-1', 'server'), lifecycle: 'planned' };
    const el = (await open(api, '/cis/1/edit', CiForm)).routeNativeElement as HTMLElement;
    expect(el.querySelectorAll('#f-lifecycle option').length).toBe(4);
  });
});

const MODEL: Metamodel = {
  version: 1,
  classes: [
    { code: 'ci', label: 'Configuration item', parent: null, description: null, is_abstract: true, deprecated: false, depth: 0, items: 0, attributes: [] },
    { code: 'host', label: 'Host', parent: 'ci', description: null, is_abstract: true, deprecated: false, depth: 1, items: 0, attributes: [] },
    { code: 'server', label: 'Server', parent: 'host', description: null, is_abstract: false, deprecated: false, depth: 2, items: 3, attributes: [] },
  ],
  rel_types: [],
  rel_rules: [],
};

describe('lifecycle rules of a class', () => {
  const host: LifecycleTransitions = { class: 'host', class_label: 'Host', transitions: [{ from: 'planned', to: 'in_stock' }, { from: 'planned', to: 'active' }] };
  const root: LifecycleTransitions = { class: 'ci', class_label: 'Configuration item', transitions: [{ from: 'active', to: 'retired' }] };

  it('takes the rules of the nearest class with rules', () => {
    expect(effectiveRules(MODEL, 'server', [root, host])?.class).toBe('host');
    expect(effectiveRules(MODEL, 'host', [root])?.class).toBe('ci');
    expect(effectiveRules(MODEL, 'server', [])).toBeNull();
  });

  it('gives one line per state with somewhere to go', () => {
    expect(ruleLines(STATES, host.transitions).map((l) => [l.from.label, l.to.map((s) => s.label)])).toEqual([['Planned', ['In stock', 'Active']]]);
  });

  it('names a change of the rules in the history of the data model', () => {
    const lines = describeMetaChange({
      id: 9,
      at: '2026-12-05T10:00:00Z',
      kind: 'lifecycle_transition',
      item: 'host: planned to in_stock',
      op: 'I',
      diff: { class: [null, 'host'], from_state: [null, 'planned'], to_state: [null, 'in_stock'] },
      change_set: null,
    });
    expect(lines[0]).toBe('Lifecycle transition added: host: planned to in_stock');
  });

  it('shows the rules on the data model page and lets an administrator set them', async () => {
    const api = new LifecycleApi();
    Object.assign(api, {
      metamodel: () => Promise.resolve(MODEL),
      metamodelHistory: () => Promise.resolve([]),
      lookupLists: () => Promise.resolve([]),
    });
    api.allRules = [host];
    const harness = await open(api, '/data-model?class=server');
    const el = harness.routeNativeElement as HTMLElement;
    expect(text(el)).toContain('This class follows the rules of Host.');
    const cells = Array.from(el.querySelectorAll('#lifecycle-rules tbody tr')).map((r) => Array.from(r.children).map((c) => text(c)));
    expect(cells).toEqual([['Planned', 'In stock, Active']]);

    const button = Array.from(el.querySelectorAll('button')).find((b) => text(b) === 'Set lifecycle rules for this class') as HTMLButtonElement;
    button.click();
    await settled(harness.fixture);
    const form = el.querySelector('form[aria-label="Lifecycle rules"]') as HTMLFormElement;
    const fromPlanned = Array.from(form.querySelectorAll('fieldset')).find((f) => text(f.querySelector('legend')) === 'From Planned') as HTMLElement;
    const toActive = Array.from(fromPlanned.querySelectorAll('label')).find((l) => text(l) === 'Active')?.querySelector('input') as HTMLInputElement;
    expect(toActive.checked).toBe(true); // the rules of Host, to start from
    toActive.click();
    await settled(harness.fixture);
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(api.setCalls).toEqual([['server', [{ from: 'planned', to: 'in_stock' }]]]);
    expect(text(el)).toContain('The lifecycle rules are saved.');
    expect(text(el)).not.toContain('This class follows the rules of Host.');
  });
});
