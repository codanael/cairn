import { provideRouter, withComponentInputBinding } from '@angular/router';
import { AttributeDefinition, Ci, CiClass, CiCriticality, Dependencies, Graph, Impact, CiIn, Job, EndOfSupportReport, ImportResult, CiPage, CiPatch, CiRelationship, Contact, ContactRole, ContactVersion, LifecycleState, LookupList, LookupValueIn, LookupValueOut, LookupValuePatch, Manufacturer, ManufacturerIn, ModelKinds, ModelRule, ModelRuleIn, PartyContact, ProductModel, ProductModelIn, ProductModelPatch, Relationship, RelationshipIn, RelationshipRule, Version } from './api';
import { ApiError, ApiService, Change, ProductModelQuery } from './api.service';
import { routes } from './app.routes';
import { CatalogApi } from './catalog-api';
import { MetamodelApi } from './metamodel-api';
import { AccessApi } from './access-api';
import { PartyApi } from './party-api';

/** An ApiService (and CatalogApi) stand-in; each test overrides what it needs. */
export class FakeApi implements Partial<ApiService>, Partial<CatalogApi> {
  lastQuery: unknown;
  page: CiPage | ApiError = { items: [], total: 0, limit: 50, offset: 0 };
  ci: Ci | ApiError = ci('1', 'demo-app-billing', 'application');
  rels: CiRelationship[] | ApiError = [];
  versions: Version[] | ApiError = [];
  classList: CiClass[] = [
    { code: 'ci', label: 'Configuration item', parent: null, is_abstract: true },
    { code: 'host', label: 'Host', parent: 'ci', is_abstract: true },
    { code: 'server', label: 'Server', parent: 'host', is_abstract: false },
    { code: 'application', label: 'Application', parent: 'ci', is_abstract: false },
  ];

  listCis(query: unknown): Promise<CiPage> {
    this.lastQuery = query;
    return settle(this.page);
  }
  getCi(): Promise<Ci> {
    return settle(this.ci);
  }
  relationships(): Promise<CiRelationship[]> {
    return settle(this.rels);
  }
  history(): Promise<Version[]> {
    return settle(this.versions);
  }
  classes(): Promise<CiClass[]> {
    return Promise.resolve(this.classList);
  }
  /** The jobs (`GET /jobs`): none. */
  jobs(): Promise<Job[]> {
    return Promise.resolve([]);
  }

  attrDefs: AttributeDefinition[] = [];
  rules: RelationshipRule[] = [];
  states: LifecycleState[] = [
    { code: 'planned', label: 'Planned', is_operational: false },
    { code: 'active', label: 'Active', is_operational: true },
  ];
  /** Every write, in order: [operation, arguments...]. */
  writes: unknown[][] = [];
  /** The next write fails with this error. */
  writeError: ApiError | null = null;

  attributes(): Promise<AttributeDefinition[]> {
    return Promise.resolve(this.attrDefs);
  }
  relationshipRules(): Promise<RelationshipRule[]> {
    return Promise.resolve(this.rules);
  }
  lifecycleStates(): Promise<LifecycleState[]> {
    return Promise.resolve(this.states);
  }
  createCi(body: CiIn, change: Change): Promise<Ci> {
    return this.write(['createCi', body, change], { ...ci('new-id', body.name, body.class), attrs: body.attrs ?? {} });
  }
  updateCi(id: string, body: CiPatch, change: Change): Promise<Ci> {
    return this.write(['updateCi', id, body, change], ci(id, body.name ?? 'x', 'server'));
  }
  deleteCi(id: string, change: Change): Promise<void> {
    return this.write(['deleteCi', id, change], undefined);
  }
  createRelationship(body: RelationshipIn, change: Change): Promise<Relationship> {
    return this.write(['createRelationship', body, change], {
      id: 'r-new',
      rel_type: body.rel_type,
      source_id: body.source_id,
      target_id: body.target_id,
      attrs: {},
      row_version: 1,
      created_at: '2026-12-01T10:00:00Z',
      deleted_at: null,
    });
  }
  deleteRelationship(id: string, change: Change): Promise<void> {
    return this.write(['deleteRelationship', id, change], undefined);
  }

  /** The answer to the next importCsv call. */
  importAnswer: ImportResult | ApiError = { applied: false, total: 0, created: 0, updated: 0, unchanged: 0, errors: 0, rows: [] };
  imports: unknown[][] = [];
  importCsv(kind: string, csv: string, apply: boolean, change: Change): Promise<ImportResult> {
    this.imports.push([kind, csv, apply, change]);
    return settle(this.importAnswer);
  }

  /** Contacts and criticality (roadmap 2.3): empty by default. */
  ciContacts: Contact[] | ApiError = [];
  contactVersions: ContactVersion[] | ApiError = [];
  owned: PartyContact[] | ApiError = [];
  roleList: ContactRole[] = [
    { code: 'owner', label: 'Owner', active: true },
    { code: 'support_team', label: 'Support team', active: true },
    { code: 'old_role', label: 'Old role', active: false },
  ];
  effectiveCriticality: CiCriticality | ApiError | null = null;

  contactRoles(): Promise<ContactRole[]> {
    return Promise.resolve(this.roleList);
  }
  contacts(): Promise<Contact[]> {
    return settle(this.ciContacts);
  }
  contactHistory(): Promise<ContactVersion[]> {
    return settle(this.contactVersions);
  }
  partyContacts(): Promise<PartyContact[]> {
    return settle(this.owned);
  }
  criticality(id: string): Promise<CiCriticality> {
    return settle(this.effectiveCriticality ?? { ci_id: id, criticality: null, effective_criticality: null, source: null, hidden_impacted: 0 });
  }
  addContact(ciId: string, partyId: string, role: string, change: Change): Promise<Contact> {
    return this.write(['addContact', ciId, partyId, role, change], {
      id: 'k-new',
      ci_id: ciId,
      role,
      role_label: role,
      party: { id: partyId, kind: 'person', name: 'x', active: true },
      row_version: 1,
      created_at: '2026-12-01T10:00:00Z',
      updated_at: '2026-12-01T10:00:00Z',
    });
  }
  removeContact(ciId: string, contactId: string, change: Change): Promise<void> {
    return this.write(['removeContact', ciId, contactId, change], undefined);
  }

  /** Lists, manufacturers and product models (roadmap 3.2): empty by default. */
  lookupListAnswer: LookupList[] | ApiError = [];
  manufacturerList: Manufacturer[] = [];
  productModelList: ProductModel[] | ApiError = [];
  modelQueries: ProductModelQuery[] = [];
  ruleList: ModelRule[] = [];
  kindsByClass: Record<string, ModelKinds> = {};
  eosReport: EndOfSupportReport | ApiError = { items: [], total: 0, limit: 200, offset: 0, within_days: 180 };

  lookupLists(): Promise<LookupList[]> {
    return settle(this.lookupListAnswer);
  }
  createLookupValue(list: string, body: LookupValueIn, change: Change): Promise<LookupValueOut> {
    return this.write(['createLookupValue', list, body, change], { list, sort_order: 100, active: true, ...body });
  }
  updateLookupValue(list: string, value: string, body: LookupValuePatch, change: Change): Promise<LookupValueOut> {
    return this.write(['updateLookupValue', list, value, body, change], { list, code: value, label: body.label ?? value, active: true, sort_order: 100 });
  }
  manufacturers(): Promise<Manufacturer[]> {
    return Promise.resolve(this.manufacturerList);
  }
  createManufacturer(body: ManufacturerIn, change: Change): Promise<Manufacturer> {
    return this.write(['createManufacturer', body, change], { id: 'mf-new', name: body.name, notes: null, row_version: 1, models: 0 });
  }
  productModels(query: ProductModelQuery = {}): Promise<ProductModel[]> {
    this.modelQueries.push(query);
    const all = this.productModelList;
    if (all instanceof ApiError || !query.id) {
      return settle(all);
    }
    return Promise.resolve(all.filter((m) => query.id?.includes(m.id)));
  }
  createProductModel(body: ProductModelIn, change: Change): Promise<ProductModel> {
    return this.write(['createProductModel', body, change], productModel('pm-new', body.name, body.kind));
  }
  updateProductModel(id: string, body: ProductModelPatch, change: Change): Promise<ProductModel> {
    return this.write(['updateProductModel', id, body, change], productModel(id, body.name ?? 'x', 'hardware'));
  }
  deleteProductModel(id: string, change: Change): Promise<void> {
    return this.write(['deleteProductModel', id, change], undefined);
  }
  modelRules(): Promise<ModelRule[]> {
    return Promise.resolve(this.ruleList);
  }
  createModelRule(body: ModelRuleIn, change: Change): Promise<ModelRule> {
    return this.write(['createModelRule', body, change], { ...body, class_label: body.class });
  }
  modelKinds(classCode: string): Promise<ModelKinds> {
    return Promise.resolve(this.kindsByClass[classCode] ?? { product_model: [], os_model: [] });
  }
  endOfSupport(withinDays = 180): Promise<EndOfSupportReport> {
    this.writes.push(['endOfSupport', withinDays]);
    return settle(this.eosReport);
  }

  /** Impact, dependencies and the graph (roadmap 2.5): nothing by default. */
  impactAnswer: Impact | ApiError | null = null;
  dependencyAnswer: Dependencies | ApiError | null = null;
  /** The graph for an item, by its id; an empty graph of the item itself when missing. */
  graphs = new Map<string, Graph | ApiError>();
  graphCalls: unknown[][] = [];

  impact(id: string, summary = false): Promise<Impact> {
    const answer = this.impactAnswer;
    if (summary && answer && !(answer instanceof ApiError)) {
      const counts: Record<string, number> = {};
      for (const r of answer.impacted) counts[r.class] = (counts[r.class] ?? 0) + 1;
      return settle({ ...answer, impacted: [], counts });
    }
    return settle(answer ?? { ci_id: id, max_depth: 10, impacted: [] });
  }
  dependencies(id: string): Promise<Dependencies> {
    return settle(this.dependencyAnswer ?? { ci_id: id, max_depth: 10, dependencies: [] });
  }
  graph(id: string, direction: Graph['direction'], depth: number, maxNodes: number): Promise<Graph> {
    this.graphCalls.push([id, direction, depth, maxNodes]);
    const empty: Graph = {
      ci_id: id, direction, max_depth: depth, max_nodes: maxNodes, total: 0, hidden: 0, truncated: false,
      nodes: [{ key: id, id, name: 'x', class: 'server', hidden: false, impact_depth: 0, dependency_depth: 0 }],
      edges: [],
    };
    return settle(this.graphs.get(id) ?? empty);
  }

  private write<T>(call: unknown[], result: T): Promise<T> {
    this.writes.push(call);
    const error = this.writeError;
    this.writeError = null;
    return error ? Promise.reject(error) : Promise.resolve(result);
  }
}

function settle<T>(value: T | ApiError): Promise<T> {
  return value instanceof ApiError ? Promise.reject(value) : Promise.resolve(value);
}

export function ci(id: string, name: string, cls: string, attrs: Record<string, unknown> = {}): Ci {
  return {
    id,
    name,
    class: cls,
    lifecycle: 'active',
    attrs,
    row_version: 1,
    created_at: '2026-12-01T10:00:00Z',
    updated_at: '2026-12-02T11:30:00Z',
    deleted_at: null,
  };
}

/** A product model of Demo Hardware, with no dates (its end of support is not known). */
export function productModel(id: string, name: string, kind: ProductModel['kind'], extra: Partial<ProductModel> = {}): ProductModel {
  return {
    id,
    manufacturer: { id: 'mf-1', name: 'Demo Hardware' },
    name,
    version: '',
    kind,
    end_of_sale: null,
    end_of_support: null,
    end_of_extended_support: null,
    eol_status: 'unknown',
    notes: null,
    items: 0,
    row_version: 1,
    created_at: '2026-12-01T10:00:00Z',
    updated_at: '2026-12-01T10:00:00Z',
    ...extra,
  };
}

export function providers(api: FakeApi) {
  return [provideRouter(routes, withComponentInputBinding()), { provide: ApiService, useValue: api }, { provide: CatalogApi, useValue: api }, { provide: MetamodelApi, useValue: api }, { provide: AccessApi, useValue: api }, { provide: PartyApi, useValue: api }];
}

export async function settled(fixture: { whenStable(): Promise<unknown>; detectChanges(): void }): Promise<void> {
  for (let i = 0; i < 3; i++) {
    await fixture.whenStable();
    fixture.detectChanges();
  }
}

/** Opens the forms of the page that stay closed until asked ("Add a contact", UX plan U12): clicks each button. */
export async function openForms(el: HTMLElement, fixture: { whenStable(): Promise<unknown>; detectChanges(): void }): Promise<void> {
  el.querySelectorAll<HTMLButtonElement>('.c-open-form > .actions > button').forEach((b) => b.click());
  await settled(fixture);
}
