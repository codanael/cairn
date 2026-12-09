import { Type } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { DuplicatesReport, Identifier, IdentifierKind, UniquenessRule, UniquenessRuleChange, UniquenessRuleIn, Version } from './api';
import { ApiError, Change } from './api.service';
import { CiDetail } from './ci-detail';
import { CiForm } from './ci-form';
import { identifierChanges, identifierRows } from './ci-identifiers';
import { Duplicates, reasonText } from './duplicates';
import { saveErrorText } from './edit';
import { describeChange } from './format';
import { IdentifierApi } from './identifier-api';
import { UniquenessRules, ruleChangeText, ruleFields, scopeText } from './uniqueness-rules';
import { FakeApi, ci, providers, settled } from './testing';

const KINDS: IdentifierKind[] = [
  { code: 'serial_number', label: 'Serial number', normalize: 'upper', description: null },
  { code: 'mac_address', label: 'MAC address', normalize: 'mac', description: null },
];

function identifier(kind: string, value: string, source: string | null = null): Identifier {
  const label = KINDS.find((k) => k.code === kind)?.label ?? kind;
  return {
    id: `id-${kind}-${value}`,
    kind,
    kind_label: label,
    value,
    normalized: value.toUpperCase(),
    source,
    row_version: 1,
    created_at: '2026-12-01T10:00:00Z',
    updated_at: '2026-12-01T10:00:00Z',
  };
}

const RULE: UniquenessRule = {
  id: 7,
  class: 'server',
  class_label: 'Server',
  identifier_kind: 'serial_number',
  attribute: null,
  field_label: 'serial number',
  scope: 'global',
  created_at: '2026-12-01T10:00:00Z',
};

/** ApiService and IdentifierApi in one stand-in, for the pages of ADR 0023. */
class IdentFake extends FakeApi {
  uniqueRules: UniquenessRule[] = [RULE];
  report: DuplicatesReport = { total: 0, limit: 100, offset: 0, pairs: [] };
  duplicateQueries: unknown[][] = [];

  identifierKinds(): Promise<IdentifierKind[]> {
    return Promise.resolve(KINDS);
  }
  uniquenessRules(): Promise<UniquenessRule[]> {
    return Promise.resolve(this.uniqueRules);
  }
  uniquenessRuleHistory(): Promise<UniquenessRuleChange[]> {
    return Promise.resolve([]);
  }
  createUniquenessRule(body: UniquenessRuleIn, change: Change): Promise<UniquenessRule> {
    this.writes.push(['createUniquenessRule', body, change]);
    if (this.writeError) {
      const e = this.writeError;
      this.writeError = null;
      return Promise.reject(e);
    }
    return Promise.resolve({ ...RULE, id: 8 });
  }
  deleteUniquenessRule(id: number, change: Change): Promise<void> {
    this.writes.push(['deleteUniquenessRule', id, change]);
    return Promise.resolve();
  }
  duplicates(cls: string | null, limit: number, offset: number): Promise<DuplicatesReport> {
    this.duplicateQueries.push([cls, limit, offset]);
    return Promise.resolve(this.report);
  }
}

async function open<T>(api: IdentFake, url: string, component: Type<T>) {
  localStorage.clear();
  TestBed.configureTestingModule({ providers: [...providers(api), { provide: IdentifierApi, useValue: api }] });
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

function click(el: HTMLElement, text: string): void {
  const button = Array.from(el.querySelectorAll('button')).find((b) => b.textContent?.trim() === text);
  if (!button) {
    throw new Error(`no button "${text}"`);
  }
  button.click();
}

async function submit(harness: RouterTestingHarness, form: Element | null): Promise<void> {
  form?.dispatchEvent(new Event('submit', { cancelable: true }));
  await settled(harness.fixture);
}

describe('identifiers (ADR 0023)', () => {
  it('sends identifiers only when they change, and refuses a row without a kind or a value', () => {
    const original = [identifier('serial_number', 'CZ-1')];
    expect(identifierChanges(identifierRows(original), original)).toEqual({ identifiers: null, error: null });
    expect(identifierChanges([{ kind: 'serial_number', value: ' CZ-2 ' }], original)).toEqual({
      identifiers: [{ kind: 'serial_number', value: 'CZ-2' }],
      error: null,
    });
    // Removing the last one sends an empty list, which removes it.
    expect(identifierChanges([{ kind: '', value: '' }], original)).toEqual({ identifiers: [], error: null });
    expect(identifierChanges([], null)).toEqual({ identifiers: null, error: null });
    expect(identifierChanges([{ kind: '', value: 'x' }], null).error).toContain('kind');
    expect(identifierChanges([{ kind: 'serial_number', value: ' ' }], null).error).toContain('value');
  });

  it('says why two items may be the same, and what a rule is about', () => {
    const labels = new Map(KINDS.map((k) => [k.code, k.label]));
    expect(reasonText({ reason: 'identifier', kind: 'serial_number', value: 'CZ-1' }, labels)).toBe('Same serial number: CZ-1');
    expect(reasonText({ reason: 'identifier', kind: 'mac_address', value: 'aa:bb' }, labels)).toBe('Same MAC address: aa:bb');
    expect(reasonText({ reason: 'same_name' }, labels)).toBe('Same name');
    expect(reasonText({ reason: 'similar_name', similarity: 0.854 }, labels)).toBe('Similar names (85 %)');
    expect(scopeText('organization')).toBe('Within each organization');
    expect(ruleChangeText({ op: 'D', rule: { class_label: 'Server', field_label: 'serial number', scope: 'global' } })).toBe(
      'Removed: Server, serial number, across all organizations',
    );
    const fields = ruleFields(KINDS, [
      { code: 'fqdn', label: 'FQDN', data_type: 'string', enum_values: null, ref_class: null, is_required: false },
      { code: 'notes', label: 'Notes', data_type: 'markdown', enum_values: null, ref_class: null, is_required: false },
    ]);
    expect(fields.map((f) => f.value)).toEqual(['kind:serial_number', 'kind:mac_address', 'attr:name', 'attr:fqdn']);
  });

  it('describes a change of an identifier in the history, and a value used already', () => {
    const version: Version = {
      at: '2026-12-01T10:00:00Z',
      change_set: { id: 'cs', actor: 'ann', reason: null, ticket: null, at: '2026-12-01T10:00:00Z' } as unknown as Version['change_set'],
      diff: { kind: [null, 'serial_number'], value: [null, 'CZ-1'], source: [null, 'csv'] },
      entity_id: 'i-1',
      kind: 'identifier',
      op: 'I',
      refs: { serial_number: 'Serial number' },
      rel_type: null,
      version: 1,
    };
    expect(describeChange(version)).toEqual(['Identifier added', 'Serial number: CZ-1', 'source: csv']);
    const text = saveErrorText(409, 'serial number "CZ-1" is already used by another item', 'The item');
    expect(text).toContain('is already used by another item');
    expect(text).not.toContain('changed by someone else');
  });

  it('shows the identifiers on the item page', async () => {
    const api = new IdentFake();
    api.ci = { ...ci('1', 'web01', 'server'), identifiers: [identifier('serial_number', 'CZ-1', 'vcenter')] };
    const { el } = await open(api, '/cis/1', CiDetail);
    const table = el.querySelector('#identifiers');
    expect(table?.textContent).toContain('Serial number');
    expect(table?.textContent).toContain('CZ-1');
    expect(table?.textContent).toContain('vcenter');
  });

  it('adds identifiers to a new item and changes them on an edit', async () => {
    const api = new IdentFake();
    const { harness, el } = await open(api, '/cis/new?class=server', CiForm);
    type(el, '#f-name', 'web01');
    click(el, 'Add an identifier');
    await settled(harness.fixture);
    type(el, '#i-kind-0', 'serial_number');
    type(el, '#i-value-0', 'cz-1');
    await submit(harness, el.querySelector('form'));
    expect(api.writes[0][1]).toMatchObject({ name: 'web01', identifiers: [{ kind: 'serial_number', value: 'cz-1' }] });
  });

  it('sends the identifiers of an edit only when they changed', async () => {
    const api = new IdentFake();
    api.ci = { ...ci('1', 'web01', 'server'), identifiers: [identifier('serial_number', 'CZ-1')] };
    const { harness, el } = await open(api, '/cis/1/edit', CiForm);
    expect((el.querySelector('#i-value-0') as HTMLInputElement).value).toBe('CZ-1');
    type(el, '#f-name', 'web02');
    await submit(harness, el.querySelector('form'));
    expect(api.writes[0][2]).toMatchObject({ name: 'web02' });
    expect(api.writes[0][2]).not.toHaveProperty('identifiers');
  });

  it('removes the last identifier of an item with an empty list', async () => {
    const api = new IdentFake();
    api.ci = { ...ci('1', 'web01', 'server'), identifiers: [identifier('serial_number', 'CZ-1')] };
    const { harness, el } = await open(api, '/cis/1/edit', CiForm);
    click(el, 'Remove');
    await settled(harness.fixture);
    await submit(harness, el.querySelector('form'));
    expect(api.writes[0][2]).toMatchObject({ identifiers: [] });
  });

  it('lists the rules, and lets an administrator add one', async () => {
    const api = new IdentFake();
    const { harness, el } = await open(api, '/uniqueness-rules', UniquenessRules);
    expect(el.querySelector('#rules')?.textContent).toContain('serial number');
    click(el, 'Add a rule');
    await settled(harness.fixture);
    type(el, '#r-class', 'server');
    await settled(harness.fixture);
    type(el, '#r-field', 'attr:name');
    (el.querySelector('input[value="organization"]') as HTMLInputElement).click();
    type(el, '#r-author', 'ann');
    await submit(harness, el.querySelector('form'));
    expect(api.writes[0]).toEqual(['createUniquenessRule', { class: 'server', scope: 'organization', attribute: 'name' }, { actor: 'ann', reason: '', ticket: '' }]);
    expect(el.textContent).toContain('The rule is added.');
  });

  it('shows why a rule cannot be added', async () => {
    const api = new IdentFake();
    api.writeError = new ApiError(422, '2 value(s) of serial number are shared by several live items, so they cannot be unique: "CZ-1" (web01, web02)');
    const { harness, el } = await open(api, '/uniqueness-rules', UniquenessRules);
    click(el, 'Add a rule');
    await settled(harness.fixture);
    type(el, '#r-class', 'server');
    await settled(harness.fixture);
    type(el, '#r-field', 'kind:serial_number');
    await submit(harness, el.querySelector('form'));
    expect(el.querySelector('[role=alert]')?.textContent).toContain('shared by several live items');
  });

  it('lists the pairs of possible duplicates, filtered by class', async () => {
    const api = new IdentFake();
    const item = (id: string, name: string) => ({
      id,
      name,
      class: 'server',
      class_label: 'Server',
      lifecycle: 'active',
      organization_id: null,
      organization_name: null,
    });
    api.report = {
      total: 1,
      limit: 100,
      offset: 0,
      pairs: [{ a: item('1', 'web01'), b: item('2', 'web-01'), reasons: [{ reason: 'identifier', kind: 'serial_number', value: 'CZ-1' }, { reason: 'same_name' }] }],
    };
    const { el } = await open(api, '/duplicates?class=server', Duplicates);
    expect(api.duplicateQueries.at(-1)).toEqual(['server', 100, 0]);
    const table = el.querySelector('#duplicates');
    expect(table?.textContent).toContain('web-01');
    expect(table?.textContent).toContain('Same serial number: CZ-1; Same name');
  });
});
