import { Type, computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter, withComponentInputBinding } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import {
  CiClass,
  DecisionIn,
  IdentRule,
  IdentRuleIn,
  IdentifierKind,
  Mapping,
  MappingRow,
  Me,
  OrganizationNode,
  OwnerRuleIn,
  OwnerRules,
  ReviewRecord,
  Source,
} from './api';
import { ApiError, ApiService, Change } from './api.service';
import { routes } from './app.routes';
import { Auth, WRITER_ROLES } from './auth';
import { ReconApi, ReviewQuery } from './recon-api';
import { IdentificationRules, SourceMapping, SyncReview, fromDrafts, kindsText, matchedByText, reviewStateText, targetText, toDraft } from './recon-rules';
import { settled } from './testing';

const SOURCE = {
  id: 2,
  code: 'vc',
  label: 'VC',
  kind: 'push',
  connector: null,
  priority: 100,
  organization: { id: 'org-it', name: 'IT' },
  subject: 'sub-feeder',
  roles: ['importer'],
  enabled: true,
  on_missing: 'mark',
  missing_grace_runs: 2,
  stale_after_hours: null,
  stop_missing_pct: 10,
  stop_update_pct: null,
  stop_create_pct: null,
  stop_min_records_pct: 50,
  first_run_approved: false,
  row_version: 3,
  created_at: '2026-12-09T10:00:00Z',
  updated_at: '2026-12-09T10:00:00Z',
  last_run: null,
  config: null,
} as Source;

const TREE: OrganizationNode[] = [
  {
    id: 'org-it',
    name: 'IT',
    parent_id: null,
    depth: 0,
    active: true,
    children: 1,
    teams: 0,
    people: 0,
  },
  {
    id: 'org-retail',
    name: 'Retail',
    parent_id: 'org-it',
    depth: 1,
    active: true,
    children: 0,
    teams: 0,
    people: 0,
  },
];
const KINDS: IdentifierKind[] = [
  {
    code: 'serial_number',
    label: 'Serial number',
    description: null,
    normalize: 'upper',
  },
  {
    code: 'hostname',
    label: 'Host name',
    description: null,
    normalize: 'fqdn',
  },
];
const CLASSES: CiClass[] = [
  { code: 'ci', label: 'Item', parent: null, is_abstract: true },
  { code: 'host', label: 'Host', parent: 'ci', is_abstract: false },
];
const RULES: IdentRule[] = [
  {
    class_code: 'ci',
    class_label: 'Item',
    priority: 1,
    kinds: ['name'],
    scope: 'organization',
  },
  {
    class_code: 'host',
    class_label: 'Host',
    priority: 1,
    kinds: ['serial_number'],
    scope: 'global',
  },
  {
    class_code: 'host',
    class_label: 'Host',
    priority: 2,
    kinds: ['hostname'],
    scope: 'organization',
  },
];

function record(id: number, extra: Partial<ReviewRecord> = {}): ReviewRecord {
  return {
    id,
    source: 'vc',
    source_label: 'VC',
    record_type: 'vm',
    key: `vm-${id}`,
    name: `web-${id}`,
    class_code: 'host',
    status: 'ambiguous',
    message: null,
    candidates: [
      {
        id: 'ci-a',
        name: 'web-a',
        class_code: 'host',
        class_label: 'Host',
        deleted: false,
      },
      {
        id: 'ci-b',
        name: 'web-b',
        class_code: 'host',
        class_label: 'Host',
        deleted: false,
      },
    ],
    decision: null,
    decided_by: null,
    decided_at: null,
    item: null,
    payload: {},
    processed_run: 7,
    last_seen_at: '2026-12-09T10:00:00Z',
    ...extra,
  };
}

class FakeRecon {
  map: Mapping = {
    source: 'vc',
    version: 4,
    rows: [
      {
        record_type: 'vm',
        target: 'name',
        from_field: 'vmName',
        transform: 'trim',
        transform_arg: null,
        class_code: 'host',
        may_create: true,
      },
    ],
  };
  owners: OwnerRules = {
    source: 'vc',
    rules: [
      {
        priority: 1,
        from_field: 'folder',
        match: 'prefix',
        value: 'retail/',
        organization_id: 'org-retail',
        organization: { id: 'org-retail', name: 'Retail' },
        on_existing: 'keep',
      },
    ],
  };
  rules: IdentRule[] = RULES;
  records: ReviewRecord[] = [record(1)];
  writes: unknown[][] = [];
  writeError: ApiError | null = null;
  queries: ReviewQuery[] = [];

  source(): Promise<Source> {
    return Promise.resolve(SOURCE);
  }
  mapping(): Promise<Mapping> {
    return Promise.resolve(this.map);
  }
  ownerRules(): Promise<OwnerRules> {
    return Promise.resolve(this.owners);
  }
  setMapping(code: string, rows: MappingRow[], version: number | null, change: Change): Promise<Mapping> {
    this.writes.push(['mapping', code, rows, version, change]);
    return this.writeError ? Promise.reject(this.writeError) : Promise.resolve({ source: code, version: 5, rows });
  }
  setOwnerRules(code: string, rules: OwnerRuleIn[], change: Change): Promise<OwnerRules> {
    this.writes.push(['owners', code, rules, change]);
    return Promise.resolve({
      source: code,
      rules: rules.map((r, i) => ({
        ...r,
        priority: i + 1,
        value: r.value ?? null,
        organization_id: r.organization_id ?? null,
        organization: null,
        on_existing: r.on_existing ?? 'keep',
      })),
    });
  }
  identificationRules(): Promise<IdentRule[]> {
    return Promise.resolve(this.rules);
  }
  setIdentificationRules(classCode: string, rules: IdentRuleIn[], change: Change): Promise<IdentRule[]> {
    this.writes.push(['ident', classCode, rules, change]);
    return this.writeError ? Promise.reject(this.writeError) : Promise.resolve(this.rules);
  }
  review(query: ReviewQuery) {
    this.queries.push(query);
    return Promise.resolve({
      items: this.records,
      limit: 100,
      offset: 0,
      more: false,
    });
  }
  decide(recordId: number, body: DecisionIn, change: Change): Promise<ReviewRecord> {
    this.writes.push(['decide', recordId, body, change]);
    if (this.writeError) return Promise.reject(this.writeError);
    const item = body.decision === 'link' ? (record(recordId).candidates.find((c) => c.id === body.ci_id) ?? null) : null;
    return Promise.resolve(
      record(recordId, {
        decision: body.decision === 'clear' ? null : body.decision,
        decided_by: change.actor,
        item,
      }),
    );
  }
}

function fakeAuth(roles: string[] | null) {
  const user = signal<Me | null>(
    roles === null
      ? null
      : {
          auth_mode: 'oidc',
          subject: 's-1',
          preferred_username: 'ana',
          name: 'Ana Example',
          roles,
        },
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

async function open<T>(recon: FakeRecon, url: string, component: Type<T>, roles: string[] | null = null) {
  localStorage.clear();
  localStorage.setItem('cairn.author', 'Ana');
  const api = {
    organizationTree: () => Promise.resolve(TREE),
    identifierKinds: () => Promise.resolve(KINDS),
    classes: () => Promise.resolve(CLASSES),
  } as unknown as ApiService;
  TestBed.configureTestingModule({
    providers: [
      provideRouter(routes, withComponentInputBinding()),
      { provide: ApiService, useValue: api },
      { provide: ReconApi, useValue: recon },
      { provide: Auth, useValue: fakeAuth(roles) },
    ],
  });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl(url, component);
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

function input(el: HTMLElement, selector: string, value: string): void {
  const field = el.querySelector(selector) as HTMLInputElement | HTMLSelectElement;
  field.value = value;
  field.dispatchEvent(new Event(field instanceof HTMLSelectElement ? 'change' : 'input'));
}

function button(el: HTMLElement, text: string): HTMLButtonElement {
  const found = [...el.querySelectorAll('button')].find((b) => b.textContent?.trim().startsWith(text));
  if (!found) throw new Error(`no button ${text}`);
  return found as HTMLButtonElement;
}

describe('reconciliation rule helpers', () => {
  it('say targets, kinds and states in words', () => {
    const labels = new Map(KINDS.map((k) => [k.code, k.label]));
    expect(targetText('attr:cpu_count')).toBe('Attribute cpu_count');
    expect(targetText('identifier:hostname')).toBe('Identifier hostname');
    expect(targetText('lifecycle')).toBe('Lifecycle');
    expect(kindsText(['serial_number', 'name'], labels)).toBe('Serial number and Class and name');
    expect(matchedByText('sticky', labels)).toBe('Same item as the run before');
    expect(matchedByText('hostname', labels)).toBe('Host name');
    expect(matchedByText(null, labels)).toBe('—');
    expect(reviewStateText('conflict')).toBe('Item of another class');
  });

  it('turn drafts into rows, or say the first problem', () => {
    const draft = toDraft({
      record_type: 'vm',
      target: 'lifecycle',
      from_field: 'power',
      transform: 'map',
      transform_arg: { on: 'active' },
    });
    expect(draft.arg).toBe('{"on":"active"}');
    expect(fromDrafts([draft])).toEqual([
      {
        record_type: 'vm',
        target: 'lifecycle',
        from_field: 'power',
        transform: 'map',
        transform_arg: { on: 'active' },
        class_code: null,
        may_create: false,
      },
    ]);
    expect(fromDrafts([{ ...draft, arg: 'not json' }])).toContain('JSON object');
    expect(fromDrafts([{ ...draft, target: 'colour' }])).toContain('Row 1: give the field of the item');
    expect(fromDrafts([{ ...draft, record_type: 'VM' }])).toContain('lower case');
    const fixed = fromDrafts([
      {
        ...draft,
        transform: 'const',
        arg: 'host',
        from_field: 'ignored',
        target: 'class',
      },
    ]);
    expect(fixed).toEqual([expect.objectContaining({ from_field: null, transform_arg: 'host' })]);
    expect(fromDrafts([{ ...draft, transform: 'none', from_field: ' ' }])).toContain('field of the record');
  });

  it('keep an identity row with no field of the record, and let it create items', () => {
    expect(targetText('identity')).toBe("Cairn's field names");
    const draft = toDraft({ record_type: 'host', target: 'identity', may_create: true });
    expect(fromDrafts([{ ...draft, from_field: 'ignored', class_code: 'server' }])).toEqual([
      {
        record_type: 'host',
        target: 'identity',
        from_field: null,
        transform: 'none',
        transform_arg: null,
        class_code: null,
        may_create: true,
      },
    ]);
    expect(fromDrafts([{ ...draft, record_type: 'Host' }])).toContain('lower case');
  });
});

describe('Mapping page', () => {
  it('is a page loaded on first use under the source', async () => {
    const { el } = await open(new FakeRecon(), '/sources/vc/mapping', SourceMapping);
    expect(el.querySelector('h1')?.textContent).toBe('Mapping of VC');
    expect(el.querySelector('a[href="/sources/vc"]')).not.toBeNull();
    expect((el.querySelector('input[aria-label="Field of the record, row 1"]') as HTMLInputElement).value).toBe('vmName');
    expect((el.querySelector('input[aria-label="Creates items, row 1"]') as HTMLInputElement).checked).toBe(true);
  });

  it('saves the mapping with its version and the change fields', async () => {
    const recon = new FakeRecon();
    const { harness, el } = await open(recon, '/sources/vc/mapping', SourceMapping);
    button(el, 'Add a field').click();
    await settled(harness.fixture);
    input(el, 'input[aria-label="Field of the item, row 2"]', 'attr:cpu_count');
    input(el, 'input[aria-label="Field of the record, row 2"]', 'numCpu');
    input(el, '#m-reason', 'Map the CPUs');
    await settled(harness.fixture);
    (el.querySelector('form[aria-label="Mapping"]') as HTMLFormElement).dispatchEvent(new Event('submit'));
    await settled(harness.fixture);
    const [kind, code, rows, version, change] = recon.writes[0] as [string, string, MappingRow[], number, Change];
    expect([kind, code, version]).toEqual(['mapping', 'vc', 4]);
    expect(rows[1]).toEqual(
      expect.objectContaining({
        record_type: 'vm',
        target: 'attr:cpu_count',
        from_field: 'numCpu',
        class_code: 'host',
      }),
    );
    expect(change).toEqual(expect.objectContaining({ actor: 'Ana', reason: 'Map the CPUs' }));
    expect(el.textContent).toContain('The mapping is saved');
  });

  it('shows a problem of a row before it sends anything, and a conflict in words', async () => {
    const recon = new FakeRecon();
    const { harness, el } = await open(recon, '/sources/vc/mapping', SourceMapping);
    input(el, 'input[aria-label="Field of the item, row 1"]', 'colour');
    await settled(harness.fixture);
    (el.querySelector('form[aria-label="Mapping"]') as HTMLFormElement).dispatchEvent(new Event('submit'));
    await settled(harness.fixture);
    expect(recon.writes).toEqual([]);
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('Row 1');

    input(el, 'input[aria-label="Field of the item, row 1"]', 'name');
    recon.writeError = new ApiError(409, 'The mapping was changed by someone else.');
    await settled(harness.fixture);
    (el.querySelector('form[aria-label="Mapping"]') as HTMLFormElement).dispatchEvent(new Event('submit'));
    await settled(harness.fixture);
    expect(el.querySelector('[role="alert"]')).not.toBeNull();
  });

  it('saves the owner rules in order', async () => {
    const recon = new FakeRecon();
    const { harness, el } = await open(recon, '/sources/vc/mapping', SourceMapping);
    button(el, 'Add a rule').click();
    await settled(harness.fixture);
    input(el, 'input[aria-label="Field, rule 2"]', 'org');
    input(el, 'select[aria-label="Test, rule 2"]', 'org_path');
    await settled(harness.fixture);
    expect(el.querySelector('input[aria-label="Value, rule 2"]')).toBeNull();
    (el.querySelector('form[aria-label="Owner rules"]') as HTMLFormElement).dispatchEvent(new Event('submit'));
    await settled(harness.fixture);
    const [, , rules] = recon.writes[0] as [string, string, OwnerRuleIn[]];
    expect(rules.map((r) => [r.from_field, r.match, r.value])).toEqual([
      ['folder', 'prefix', 'retail/'],
      ['org', 'org_path', null],
    ]);
    expect(el.textContent).toContain('The owner rules are saved');
  });

  it('is read-only for a user who is not an administrator', async () => {
    const { el } = await open(new FakeRecon(), '/sources/vc/mapping', SourceMapping, ['reader']);
    expect(el.querySelector('form')).toBeNull();
    expect(el.querySelector('#mapping')?.textContent).toContain('Name (creates items)');
    expect(el.querySelector('#owner-rules')?.textContent).toContain('folder starts with "retail/": Retail');
  });
});

describe('Identification rules page', () => {
  it('lists the rules with their kinds in words', async () => {
    const { el } = await open(new FakeRecon(), '/identification-rules', IdentificationRules, ['reader']);
    expect(el.querySelector('h1')?.textContent).toBe('Identification rules');
    const rows = [...el.querySelectorAll('#ident-rules tbody tr')].map((r) => [...r.children].map((c) => c.textContent?.trim()));
    expect(rows).toContainEqual(['Host', '1', 'Serial number', 'All items']);
    expect(rows).toContainEqual(['Host', '2', 'Host name', 'Items of the same organization']);
    expect(rows).toContainEqual(['Item', '1', 'Class and name', 'Items of the same organization']);
    expect(el.querySelector('form')).toBeNull();
  });

  it('lets an administrator change the rules of a class', async () => {
    const recon = new FakeRecon();
    const { harness, el } = await open(recon, '/identification-rules', IdentificationRules);
    input(el, '#ir-class', 'host');
    await settled(harness.fixture);
    expect((el.querySelector('#ir-kinds-0') as HTMLInputElement).value).toBe('serial_number');
    button(el, 'Remove rule 2').click();
    await settled(harness.fixture);
    input(el, '#ir-kinds-0', 'serial_number, hostname');
    await settled(harness.fixture);
    (el.querySelector('form[aria-label="Rules of a class"]') as HTMLFormElement).dispatchEvent(new Event('submit'));
    await settled(harness.fixture);
    expect(recon.writes[0].slice(0, 3)).toEqual(['ident', 'host', [{ kinds: ['serial_number', 'hostname'], scope: 'global' }]]);
    expect(el.textContent).toContain('The rules are saved');
  });

  it('asks for a kind before it sends a rule', async () => {
    const recon = new FakeRecon();
    const { harness, el } = await open(recon, '/identification-rules', IdentificationRules);
    input(el, '#ir-class', 'ci');
    await settled(harness.fixture);
    button(el, 'Add a rule').click();
    await settled(harness.fixture);
    (el.querySelector('form[aria-label="Rules of a class"]') as HTMLFormElement).dispatchEvent(new Event('submit'));
    await settled(harness.fixture);
    expect(recon.writes).toEqual([]);
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('Rule 2: give at least one identifier kind');
  });
});

describe('Records to review page', () => {
  it('links a record to the item a person picks', async () => {
    const recon = new FakeRecon();
    const { harness, el } = await open(recon, '/sync-review', SyncReview);
    expect(el.querySelector('h1')?.textContent).toBe('Records to review');
    expect(el.querySelector('#review tbody tr')?.textContent).toContain('Several items match');
    expect(button(el, 'Link').disabled).toBe(true);
    const radio = el.querySelector('input[type="radio"][value="ci-b"]') as HTMLInputElement;
    radio.checked = true;
    radio.dispatchEvent(new Event('change'));
    await settled(harness.fixture);
    button(el, 'Link').click();
    await settled(harness.fixture);
    expect(recon.writes[0]).toEqual(['decide', 1, { decision: 'link', ci_id: 'ci-b' }, { actor: 'Ana' }]);
    expect(el.querySelector('#review tbody tr')?.textContent).toContain('Link to web-b by Ana');
  });

  it('creates or ignores, and says when it cannot', async () => {
    const recon = new FakeRecon();
    recon.records = [record(1, { status: 'unmatched', candidates: [] })];
    const { harness, el } = await open(recon, '/sync-review', SyncReview);
    expect([...el.querySelectorAll('#review button')].map((b) => b.textContent?.trim().split(' ')[0])).toEqual(['New', 'Ignore']);
    button(el, 'Ignore').click();
    await settled(harness.fixture);
    expect(recon.writes[0]).toEqual(['decide', 1, { decision: 'ignore', ci_id: null }, { actor: 'Ana' }]);
    recon.writeError = new ApiError(403, 'You may not change items of this organization.');
    button(el, 'New item').click();
    await settled(harness.fixture);
    expect(el.querySelector('[role="alert"]')).not.toBeNull();
  });

  it('says when no record waits', async () => {
    const recon = new FakeRecon();
    recon.records = [];
    const { el } = await open(recon, '/sync-review', SyncReview);
    expect(el.textContent).toContain('No records wait for a decision.');
  });
});
