import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { AttributeDefinition, ClassRights, MetaAttribute, Metamodel, MetamodelChange, RelAttributeIn, Relationship, RelationshipPatch, RelationshipRule } from './api';
import { ApiError, Change } from './api.service';
import { Auth } from './auth';
import { CiDetail } from './ci-detail';
import { describeMetaChange } from './data-model-logic';
import { edgeAttributes, mergeGraph } from './ci-graph';
import { relAttributeText } from './format';
import { FakeApi, openForms, providers, settled } from './testing';

/** The fake API, with the change of the attributes of a relationship (ADR 0025). */
class LinkApi extends FakeApi {
  updateRelationship(id: string, body: RelationshipPatch, change: Change): Promise<Relationship> {
    this.writes.push(['updateRelationship', id, body, change]);
    const error = this.writeError;
    this.writeError = null;
    const answer: Relationship = {
      id,
      rel_type: 'data_flow',
      source_id: '1',
      target_id: '2',
      attrs: {},
      row_version: 2,
      created_at: '2026-12-01T10:00:00Z',
      deleted_at: null,
    };
    return error ? Promise.reject(error) : Promise.resolve(answer);
  }
}

const protocol: AttributeDefinition = {
  code: 'protocol',
  label: 'Protocol',
  data_type: 'lookup',
  enum_values: null,
  ref_class: null,
  is_required: false,
  lookup_list: 'protocol',
  lookup_values: [
    { code: 'https', label: 'HTTPS', active: true },
    { code: 'tcp', label: 'TCP', active: true },
  ],
};
const port: AttributeDefinition = { code: 'port', label: 'Port', data_type: 'int', enum_values: null, ref_class: null, is_required: false };

const flowRule: RelationshipRule = {
  rel_type: 'data_flow',
  direction: 'outgoing',
  label: 'sends data to',
  other_class: 'application',
  other_class_label: 'Application',
  max_targets: null,
  attributes: [port, protocol],
};

async function open(api: FakeApi) {
  TestBed.configureTestingModule({ providers: providers(api) });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl('/cis/1', CiDetail);
  await settled(harness.fixture);
  return { harness, el: harness.routeNativeElement as HTMLElement };
}

function type(el: HTMLElement, selector: string, value: string): void {
  const input = el.querySelector(selector) as HTMLInputElement | HTMLSelectElement;
  input.value = value;
  input.dispatchEvent(new Event(input.tagName === 'SELECT' ? 'change' : 'input'));
}

describe('Attributes on relationships', () => {
  it('reads the attributes with the labels and list values of their type', () => {
    expect(relAttributeText({ protocol: 'https', port: 443 }, [port, protocol])).toBe('Port: 443 · Protocol: HTTPS');
    expect(relAttributeText({ colour: 'red' }, [])).toBe('colour: red');
    expect(relAttributeText(undefined, [port])).toBe('');
  });

  it('shows the attributes of a relationship on the item page', async () => {
    const api = new LinkApi();
    api.rules = [flowRule];
    api.rels = [
      { id: 'r1', rel_type: 'data_flow', direction: 'outgoing', label: 'sends data to', ci: { id: '2', name: 'billing', class: 'application' }, attrs: { protocol: 'https', port: 443 }, row_version: 3 },
    ];
    const { el } = await open(api);
    expect(el.querySelector('.rel-attrs')?.textContent).toContain('Port: 443 · Protocol: HTTPS');
  });

  it('changes the attributes of a relationship, sending only what changed and its version', async () => {
    const api = new LinkApi();
    api.rules = [flowRule];
    api.rels = [
      { id: 'r1', rel_type: 'data_flow', direction: 'outgoing', label: 'sends data to', ci: { id: '2', name: 'billing', class: 'application' }, attrs: { protocol: 'https', port: 443 }, row_version: 3 },
    ];
    const { harness, el } = await open(api);
    (el.querySelector('#change-r1') as HTMLButtonElement).click();
    await settled(harness.fixture);
    expect(el.textContent).toContain('Change "sends data to billing"');
    expect((el.querySelector('#re-r1-a-port') as HTMLInputElement).value).toBe('443');
    type(el, '#re-r1-a-port', 'many');
    el.querySelector('app-rel-edit form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(el.textContent).toContain('Port must be a whole number.');
    expect(api.writes).toEqual([]);
    type(el, '#re-r1-a-port', '8443');
    type(el, '#re-r1-a-protocol', '');
    type(el, '#re-r1-reason', 'new port');
    el.querySelector('app-rel-edit form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(api.writes[0]).toEqual([
      'updateRelationship',
      'r1',
      { attrs: { port: 8443, protocol: null }, row_version: 3 },
      expect.objectContaining({ reason: 'new port' }),
    ]);
    expect(el.querySelector('app-rel-edit')).toBeNull();
  });

  it('says so when someone else changed the relationship first', async () => {
    const api = new LinkApi();
    api.rules = [flowRule];
    api.rels = [
      { id: 'r1', rel_type: 'data_flow', direction: 'outgoing', label: 'sends data to', ci: { id: '2', name: 'billing', class: 'application' }, attrs: { port: 443 }, row_version: 1 },
    ];
    const { harness, el } = await open(api);
    (el.querySelector('#change-r1') as HTMLButtonElement).click();
    await settled(harness.fixture);
    api.writeError = new ApiError(409, 'the relationship was changed by someone else: read it again');
    type(el, '#re-r1-a-port', '80');
    el.querySelector('app-rel-edit form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(el.querySelector('app-rel-edit [role=alert]')?.textContent).toContain('changed by someone else');
  });

  it('offers no change for a relationship whose type has no attributes', async () => {
    const api = new LinkApi();
    api.rules = [{ ...flowRule, rel_type: 'runs_on', attributes: [] }];
    api.rels = [{ id: 'r1', rel_type: 'runs_on', direction: 'outgoing', label: 'runs on', ci: { id: '2', name: 'srv', class: 'server' } }];
    const { el } = await open(api);
    expect(el.querySelector('#change-r1')).toBeNull();
    expect(el.querySelector('#remove-r1')).not.toBeNull();
  });

  it('adds a relationship with the attributes of its type', async () => {
    const api = new LinkApi();
    api.rules = [flowRule];
    api.page = { items: [{ id: '9', class: 'application', name: 'billing', lifecycle: 'active', created_at: '', updated_at: '' }], total: 1, limit: 21, offset: 0 };
    const { harness, el } = await open(api);
    // Changed for UX plan U12: the form stays closed until its button is clicked.
    await openForms(el, harness.fixture);
    type(el, '#r-type', '0');
    await settled(harness.fixture);
    const radio = el.querySelector('input[name=r-other]') as HTMLInputElement;
    radio.checked = true;
    radio.dispatchEvent(new Event('change'));
    const choices = Array.from((el.querySelector('#r-a-protocol') as HTMLSelectElement).options).map((o) => o.textContent?.trim());
    expect(choices).toEqual(['Not set', 'HTTPS', 'TCP']);
    type(el, '#r-a-protocol', 'tcp');
    type(el, '#r-a-port', '5432');
    await settled(harness.fixture);
    el.querySelector('app-rel-add form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(api.writes[0]).toEqual([
      'createRelationship',
      { rel_type: 'data_flow', source_id: '1', target_id: '9', attrs: { port: 5432, protocol: 'tcp' } },
      expect.anything(),
    ]);
  });

  it('puts the attributes of an edge in its tooltip', () => {
    expect(edgeAttributes({ port: 5432, source_port: 'eth0' })).toBe(' · port: 5432 · source port: eth0');
    expect(edgeAttributes(undefined)).toBe('');
    const drawn = mergeGraph(
      new Map(),
      [],
      {
        ci_id: 'db',
        direction: 'impact',
        max_depth: 3,
        max_nodes: 150,
        total: 1,
        hidden: 0,
        truncated: false,
        nodes: [
          { key: 'db', id: 'db', name: 'db', class: 'database_instance', hidden: false, impact_depth: 0, dependency_depth: null },
          { key: 'app', id: 'app', name: 'app', class: 'application', hidden: false, impact_depth: 1, dependency_depth: null },
        ],
        edges: [{ from: 'db', to: 'app', rel_type: 'depends_on', attrs: { port: 5432 } }],
      },
      'impact',
      null,
    );
    expect(drawn.edges).toEqual([{ from: 'db', to: 'app', rel_type: 'depends_on', attrs: { port: 5432 } }]);
  });
});

/** The data model page of an administrator, with one relationship type that has an attribute. */
class AdminApi extends FakeApi {
  calls: unknown[][] = [];
  data: Metamodel = {
    version: 2,
    classes: [{ code: 'ci', label: 'Configuration item', parent: null, description: null, is_abstract: true, deprecated: false, depth: 0, items: 0, attributes: [] }],
    rel_types: [
      {
        code: 'data_flow', forward_label: 'sends data to', reverse_label: 'receives data from', impact_flows: 'none', provider_mode: 'all_required',
        is_symmetric: false, is_containment: false, relationships: 2,
        attributes: [{ code: 'port', label: 'Port', data_type: 'int', enum_values: null, ref_class: null, is_required: false, help_text: null }],
      },
    ],
    rel_rules: [],
  };
  metamodel(): Promise<Metamodel> {
    return Promise.resolve(this.data);
  }
  metamodelHistory(): Promise<MetamodelChange[]> {
    return Promise.resolve([]);
  }
  myRights(): Promise<ClassRights[]> {
    return Promise.resolve([]);
  }
  myOrganizations() {
    return Promise.resolve({ checked: false, all: true, default_organization_id: null, organizations: [] });
  }
  createRelAttribute(relType: string, body: RelAttributeIn, change: Change): Promise<MetaAttribute> {
    this.calls.push(['createRelAttribute', relType, body, change]);
    return Promise.resolve({ ...body, enum_values: null, ref_class: null, is_required: false, help_text: null });
  }
}

function adminAuth() {
  const user = signal({ auth_mode: 'oidc' as const, subject: 's-1', preferred_username: 'ada', name: 'Ada', roles: ['admin'] });
  return {
    mode: signal('oidc'),
    status: signal('ready'),
    user,
    error: signal<string | null>(null),
    canWrite: computed(() => true),
    displayName: computed(() => 'Ada'),
    signOut: vi.fn(),
    signInAgain: vi.fn(),
  };
}

describe('Attributes of relationship types on the data model page', () => {
  it('lists them and adds one, without the type "link to an item"', async () => {
    const api = new AdminApi();
    TestBed.configureTestingModule({ providers: [...providers(api), { provide: Auth, useValue: adminAuth() }] });
    const harness = await RouterTestingHarness.create('/data-model?tab=types');
    await settled(harness.fixture);
    await settled(harness.fixture);
    const page = harness.routeNativeElement as HTMLElement;
    const row = Array.from(page.querySelectorAll('#rel-types + table tbody tr'))[0];
    expect(row.textContent).toContain('Port');
    expect(row.textContent).toContain('Whole number');
    (page.querySelector('[aria-label="New attribute of sends data to"]') as HTMLButtonElement).click();
    await settled(harness.fixture);
    const types = Array.from((page.querySelector('#af-type') as HTMLSelectElement).options).map((o) => o.value);
    expect(types).toContain('lookup');
    expect(types).not.toContain('ci_ref');
    type(page, '#af-code', 'protocol');
    type(page, '#af-label', 'Protocol');
    page.querySelector('app-attribute-form form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await settled(harness.fixture);
    expect(api.calls[0]).toEqual([
      'createRelAttribute',
      'data_flow',
      { code: 'protocol', label: 'Protocol', data_type: 'string', enum_values: null, is_required: false, help_text: null },
      expect.anything(),
    ]);
  });

  it('describes a change of a relationship attribute in words', () => {
    const change: MetamodelChange = {
      id: 3, at: '2026-12-09T10:00:00Z', kind: 'rel_attribute', item: 'data_flow.port', op: 'I', diff: { label: [null, 'Port'] }, change_set: null,
    };
    expect(describeMetaChange(change)).toEqual(['Relationship attribute added: data_flow.port', 'label: Port']);
  });
});
