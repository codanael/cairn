import { Injectable, PendingTasks } from '@angular/core';
import {
  ClassLifecycleTransitions,
  DeletedCiPage,
  RestoreResult,
  IdentifierKind,
  SubnetAddresses,
  ModelKinds,
  ProductModel,
  LookupList,
  Dependencies,
  Graph,
  Impact,
  CiCriticality,
  Contact,
  ContactRole,
  ContactVersion,
  MyOrganizations,
  ApiCallPage,
  AttributeDefinition,
  Ci,
  CiClass,
  CiIn,
  CiPage,
  CiPatch,
  CiRelationship,
  ClassRights,
  ClientConfig,
  ImportResult,
  Job,
  LifecycleState,
  LocationNode,
  Me,
  Relationship,
  RelationshipIn,
  RelationshipPatch,
  RelationshipRule,
  Schedule,
  Version,
  OrganizationNode,
  PersonPage,
  TeamPage,
} from './api';
import { addContact } from './api/sdk/addContact.gen';
import { ciContacts } from './api/sdk/ciContacts.gen';
import { ciCriticality } from './api/sdk/ciCriticality.gen';
import { ciGraph } from './api/sdk/ciGraph.gen';
import { ciRelationships } from './api/sdk/ciRelationships.gen';
import { classAttributes } from './api/sdk/classAttributes.gen';
import { classLifecycleTransitions } from './api/sdk/classLifecycleTransitions.gen';
import { classModelKinds } from './api/sdk/classModelKinds.gen';
import { classRelationshipRules } from './api/sdk/classRelationshipRules.gen';
import { clientConfig } from './api/sdk/clientConfig.gen';
import { contactHistory } from './api/sdk/contactHistory.gen';
import { createCi } from './api/sdk/createCi.gen';
import { createRelationship } from './api/sdk/createRelationship.gen';
import { deleteCi } from './api/sdk/deleteCi.gen';
import { deleteRelationship } from './api/sdk/deleteRelationship.gen';
import { dependencies } from './api/sdk/dependencies.gen';
import { getCi } from './api/sdk/getCi.gen';
import { history_ } from './api/sdk/history.gen';
import { impact } from './api/sdk/impact.gen';
import { importCis } from './api/sdk/importCis.gen';
import { importRelationships } from './api/sdk/importRelationships.gen';
import { listApiCalls } from './api/sdk/listApiCalls.gen';
import { listCis } from './api/sdk/listCis.gen';
import { listClasses } from './api/sdk/listClasses.gen';
import { listContactRoles } from './api/sdk/listContactRoles.gen';
import { listDeletedCis } from './api/sdk/listDeletedCis.gen';
import { listIdentifierKinds } from './api/sdk/listIdentifierKinds.gen';
import { listJobs } from './api/sdk/listJobs.gen';
import { listLifecycleStates } from './api/sdk/listLifecycleStates.gen';
import { listLookupLists } from './api/sdk/listLookupLists.gen';
import { listPeople } from './api/sdk/listPeople.gen';
import { listProductModels } from './api/sdk/listProductModels.gen';
import { listSchedules } from './api/sdk/listSchedules.gen';
import { listTeams } from './api/sdk/listTeams.gen';
import { locationTree } from './api/sdk/locationTree.gen';
import { me } from './api/sdk/me.gen';
import { myOrganizations } from './api/sdk/myOrganizations.gen';
import { myRights } from './api/sdk/myRights.gen';
import { organizationTree } from './api/sdk/organizationTree.gen';
import { removeContact } from './api/sdk/removeContact.gen';
import { restoreCi } from './api/sdk/restoreCi.gen';
import { runSchedule } from './api/sdk/runSchedule.gen';
import { subnetAddresses } from './api/sdk/subnetAddresses.gen';
import { updateCi } from './api/sdk/updateCi.gen';
import { updateRelationship } from './api/sdk/updateRelationship.gen';
import { updateSchedule } from './api/sdk/updateSchedule.gen';
import { client } from './api/client.gen';
import { whenDrawn } from './ui/later';

/** An API call that failed. `status` is null when the server could not be reached at all. */
export class ApiError extends Error {
  constructor(
    readonly status: number | null,
    message: string,
    /** The error body the server sent, if any. */
    readonly body: unknown = null,
  ) {
    super(message);
  }
}

interface Reply<T> {
  data?: T;
  error?: unknown;
  response?: Response;
}

function detail(error: unknown): string {
  if (typeof error === 'object' && error !== null && 'detail' in error && typeof error.detail === 'string') {
    return error.detail;
  }
  return '';
}

/** Where unwrap() tells Angular that a call is under way; set once at start (app.config.ts). */
let pendingCalls: PendingTasks | null = null;

/**
 * Tells Angular of each API call, so `ApplicationRef.whenStable()` (and `whenSettled` of ui/later.ts) waits for the
 * answers: print and the scroll to a section need the whole page. app.config.ts calls it at start.
 */
export function trackApiCalls(tasks: PendingTasks | null): void {
  pendingCalls = tasks;
}

/** Run a call of the generated client and turn any failure into an ApiError. */
export async function unwrap<T>(run: () => Promise<Reply<T>>): Promise<T> {
  const done = pendingCalls?.add();
  try {
    return await answer(run);
  } finally {
    // The call ends for Angular once the page has drawn its answer: the next call it starts is under way by then.
    if (done) {
      whenDrawn(done);
    }
  }
}

async function answer<T>(run: () => Promise<Reply<T>>): Promise<T> {
  let reply: Reply<T>;
  try {
    reply = await run();
  } catch {
    throw new ApiError(null, 'The server cannot be reached.');
  }
  if (reply.response?.ok && reply.data !== undefined) {
    return reply.data;
  }
  throw new ApiError(reply.response?.status ?? null, detail(reply.error), reply.error ?? null);
}

export interface JobQuery {
  state?: Job['state'];
  /** Only the jobs that failed or are late; `state` is not used then. */
  attention?: boolean;
  kind?: string;
  limit?: number;
}

export interface CiQuery {
  q?: string;
  /** With `q`: find each word in the name, the attribute values and the identifiers, not only in the name. */
  everywhere?: boolean;
  class?: string;
  /** Only the items this organization owns. */
  organization?: string;
  /** With `organization`: also those of its sub-organizations. */
  include_sub_organizations?: boolean;
  /** The organization scope of the top bar (UX plan step U18): these organizations, those under them, the shared ones. */
  scope?: string[];
  /** Only the items with one of these business criticalities. */
  criticality?: NonNullable<CiCriticality['criticality']>[];
  /** Only the items whose product model or operating system is this model. */
  product_model?: string;
  /** Only the items whose end of support has one of these statuses. */
  eol_status?: ProductModel['eol_status'][];
  /** Also the retired and disposed items (left out by default). */
  include_obsolete?: boolean;
  limit?: number;
  offset?: number;
}

/** A search of deleted items. */
export interface DeletedQuery {
  q?: string;
  class?: string;
  limit?: number;
  offset?: number;
}

/** A search of people or teams. */
export interface PartyQuery {
  q?: string;
  /** Only those of this organization. */
  organization?: string;
  include_inactive?: boolean;
  /** People only: those with a user name, and `q` also matches its start (the mention picker of notes). */
  with_username?: boolean;
  limit?: number;
  offset?: number;
}

/** A search of product models. */
export interface ProductModelQuery {
  q?: string;
  kind?: ProductModel['kind'];
  manufacturer?: string;
  /** Only these models. */
  id?: string[];
  eol_status?: ProductModel['eol_status'][];
}

export interface ApiCallQuery {
  actor?: string;
  /** Only the calls whose address names this item. */
  ci_id?: string;
  status?: number[];
  route?: string;
  /** ISO time with a time zone, included. */
  from?: string;
  /** ISO time with a time zone, excluded. */
  to?: string;
  limit?: number;
  offset?: number;
}

function isImportResult(value: unknown): value is ImportResult {
  return typeof value === 'object' && value !== null && 'rows' in value && Array.isArray(value.rows);
}

/** Who makes a change and why: stored with every version it writes. */
export interface Change {
  actor: string;
  reason?: string;
  ticket?: string;
}

/**
 * The change headers. Headers hold only Latin-1, so the values are sent percent-encoded (UTF-8).
 * `X-Cairn-Origin: ui` marks the change sets of the web UI (CSV imports are always `csv`).
 */
export function changeHeaders(change: Change): Record<string, string> {
  const headers: Record<string, string> = { 'X-Cairn-Origin': 'ui' };
  const put = (name: string, value: string | undefined) => {
    if (value?.trim()) {
      headers[name] = encodeURIComponent(value.trim());
    }
  };
  put('X-Actor', change.actor);
  put('X-Change-Reason', change.reason);
  put('X-Change-Ticket', change.ticket);
  return headers;
}

/** What the sign-in gives the API calls (see `auth.ts`). */
export interface AuthHooks {
  /** The access token to send, or null when sign-in is off. May refresh the token first. */
  token(): Promise<string | null>;
  /** The API refused the token (401): sign in again. */
  unauthorized(): void;
}

let hooks: AuthHooks | null = null;
let installed = false;

/**
 * Add the bearer token to every API call, and report a 401. The interceptors are added once; `useAuth` only
 * changes which hooks they call (tests call it again).
 */
export function useAuth(next: AuthHooks | null): void {
  if (next !== null && !installed) {
    installed = true;
    client.interceptors.request.use(async (request) => {
      const token = hooks ? await hooks.token() : null;
      if (token) {
        request.headers.set('Authorization', `Bearer ${token}`);
      }
      return request;
    });
    client.interceptors.response.use((response) => {
      if (response.status === 401 && hooks) {
        hooks.unauthorized();
      }
      return response;
    });
  }
  hooks = next;
}

/** Access to the Cairn API (same origin). */
@Injectable({ providedIn: 'root' })
export class ApiService {
  /** The sign-in settings. Public: read before anyone signs in. */
  config(): Promise<ClientConfig> {
    return unwrap(() => clientConfig());
  }

  /** The signed-in user and their roles in Cairn. */
  me(): Promise<Me> {
    return unwrap(() => me());
  }

  /** What the signed-in user may do on each class. */
  myRights(): Promise<ClassRights[]> {
    return unwrap(() => myRights());
  }

  /** The organizations the signed-in user may read or write, with the level. */
  myOrganizations(): Promise<MyOrganizations> {
    return unwrap(() => myOrganizations());
  }

  /** Every list of values, with its values (inactive ones too) and the attributes that use it. */
  lookupLists(): Promise<LookupList[]> {
    return unwrap(() => listLookupLists());
  }

  /** Product models, by manufacturer, name and version. */
  productModels(query: ProductModelQuery = {}): Promise<ProductModel[]> {
    return unwrap(() => listProductModels({ query }));
  }

  /** The kinds of model an item of this class may point to, in each field. */
  modelKinds(classCode: string): Promise<ModelKinds> {
    return unwrap(() => classModelKinds({ path: { code: classCode } }));
  }

  listCis(query: CiQuery): Promise<CiPage> {
    return unwrap(() => listCis({ query }));
  }

  getCi(id: string): Promise<Ci> {
    return unwrap(() => getCi({ path: { ci_id: id } }));
  }

  relationships(id: string): Promise<CiRelationship[]> {
    return unwrap(() => ciRelationships({ path: { ci_id: id } }));
  }

  history(id: string): Promise<Version[]> {
    return unwrap(() => history_({ path: { ci_id: id } }));
  }

  /** The kinds of identifier (serial number, host name...), in their order (ADR 0024). */
  identifierKinds(): Promise<IdentifierKind[]> {
    return unwrap(() => listIdentifierKinds());
  }

  classes(): Promise<CiClass[]> {
    return unwrap(() => listClasses());
  }

  attributes(classCode: string): Promise<AttributeDefinition[]> {
    return unwrap(() => classAttributes({ path: { code: classCode } }));
  }

  relationshipRules(classCode: string): Promise<RelationshipRule[]> {
    return unwrap(() => classRelationshipRules({ path: { code: classCode } }));
  }

  lifecycleStates(): Promise<LifecycleState[]> {
    return unwrap(() => listLifecycleStates());
  }

  createCi(body: CiIn, change: Change): Promise<Ci> {
    return unwrap(() => createCi({ body, headers: changeHeaders(change) }));
  }

  updateCi(id: string, body: CiPatch, change: Change): Promise<Ci> {
    return unwrap(() => updateCi({ path: { ci_id: id }, body, headers: changeHeaders(change) }));
  }

  /** The deleted items the user may read, the latest deleted first. */
  deletedCis(query: DeletedQuery): Promise<DeletedCiPage> {
    return unwrap(() => listDeletedCis({ query }));
  }

  /** Bring a deleted item back, with the relationships deleted with it that the rules still allow. */
  restoreCi(id: string, change: Change): Promise<RestoreResult> {
    return unwrap(() => restoreCi({ path: { ci_id: id }, headers: changeHeaders(change) }));
  }

  /** The changes of lifecycle the items of a class may make (ADR 0027). */
  classLifecycleTransitions(classCode: string): Promise<ClassLifecycleTransitions> {
    return unwrap(() => classLifecycleTransitions({ path: { code: classCode } }));
  }

  deleteCi(id: string, change: Change): Promise<void> {
    return unwrap(() => deleteCi({ path: { ci_id: id }, headers: changeHeaders(change) })).then(() => undefined);
  }

  createRelationship(body: RelationshipIn, change: Change): Promise<Relationship> {
    return unwrap(() => createRelationship({ body, headers: changeHeaders(change) }));
  }

  /** Change the attributes of a relationship (ADR 0025): a merge patch, refused (409) when it changed since `row_version`. */
  updateRelationship(id: string, body: RelationshipPatch, change: Change): Promise<Relationship> {
    return unwrap(() => updateRelationship({ path: { rel_id: id }, body, headers: changeHeaders(change) }));
  }

  deleteRelationship(id: string, change: Change): Promise<void> {
    return unwrap(() => deleteRelationship({ path: { rel_id: id }, headers: changeHeaders(change) })).then(() => undefined);
  }

  /**
   * Check a CSV file, or with `apply` import it. A file whose rows have errors gives their list, never a throw;
   * nothing is written then.
   */
  async importCsv(kind: 'cis' | 'relationships', csv: string, apply: boolean, change: Change): Promise<ImportResult> {
    const run = kind === 'cis' ? importCis : importRelationships;
    try {
      return await unwrap(() => run({ body: csv, query: { apply }, headers: changeHeaders(change) }));
    } catch (e) {
      if (e instanceof ApiError && isImportResult(e.body)) {
        return e.body;
      }
      throw e;
    }
  }

  /** Every item impacted if this one fails, nearest first; with `summary`, only the counts by class. */
  impact(id: string, summary = false): Promise<Impact> {
    return unwrap(() => impact({ path: { ci_id: id }, query: summary ? { summary } : undefined }));
  }

  /** Every item this one depends on, nearest first. */
  dependencies(id: string): Promise<Dependencies> {
    return unwrap(() => dependencies({ path: { ci_id: id } }));
  }

  /** The impact or the dependencies of an item as nodes and edges to draw. */
  graph(id: string, direction: Graph['direction'], depth: number, maxNodes: number): Promise<Graph> {
    return unwrap(() => ciGraph({ path: { ci_id: id }, query: { direction, depth, max_nodes: maxNodes } }));
  }

  /** The IP addresses recorded in a subnet, by address (ADR 0026). */
  subnetAddresses(id: string): Promise<SubnetAddresses> {
    return unwrap(() => subnetAddresses({ path: { ci_id: id } }));
  }

  /** The business criticality of an item and the one that counts for it. */
  criticality(id: string): Promise<CiCriticality> {
    return unwrap(() => ciCriticality({ path: { ci_id: id } }));
  }

  /** The roles a person or a team may have on an item. */
  contactRoles(): Promise<ContactRole[]> {
    return unwrap(() => listContactRoles());
  }

  /** The people and teams with a role on an item. */
  contacts(ciId: string): Promise<Contact[]> {
    return unwrap(() => ciContacts({ path: { ci_id: ciId } }));
  }

  addContact(ciId: string, partyId: string, role: string, change: Change): Promise<Contact> {
    return unwrap(() => addContact({ path: { ci_id: ciId }, body: { party_id: partyId, role }, headers: changeHeaders(change) }));
  }

  removeContact(ciId: string, contactId: string, change: Change): Promise<void> {
    return unwrap(() => removeContact({ path: { ci_id: ciId, contact_id: contactId }, headers: changeHeaders(change) })).then(() => undefined);
  }

  /** Versions of the contacts of an item, oldest first. */
  contactHistory(ciId: string): Promise<ContactVersion[]> {
    return unwrap(() => contactHistory({ path: { ci_id: ciId } }));
  }

  /** Every place (site, building, room, datacenter), depth first. */
  locationTree(): Promise<LocationNode[]> {
    return unwrap(() => locationTree());
  }

  /** Every organization, depth first. */
  organizationTree(includeInactive = false): Promise<OrganizationNode[]> {
    return unwrap(() => organizationTree({ query: { include_inactive: includeInactive } }));
  }

  listTeams(query: PartyQuery): Promise<TeamPage> {
    return unwrap(() => listTeams({ query }));
  }

  listPeople(query: PartyQuery): Promise<PersonPage> {
    return unwrap(() => listPeople({ query }));
  }

  /** Write calls and refused calls, newest first (administrators and the RSSI). */
  apiCalls(query: ApiCallQuery): Promise<ApiCallPage> {
    return unwrap(() => listApiCalls({ query }));
  }

  jobs(query: JobQuery): Promise<Job[]> {
    return unwrap(() => listJobs({ query }));
  }

  schedules(): Promise<Schedule[]> {
    return unwrap(() => listSchedules());
  }

  /** Add a job of the schedule to the queue now. */
  runSchedule(name: string, change: Change): Promise<Job> {
    return unwrap(() => runSchedule({ path: { name }, headers: changeHeaders(change) }));
  }

  setScheduleEnabled(name: string, enabled: boolean, change: Change): Promise<Schedule> {
    return unwrap(() => updateSchedule({ path: { name }, body: { enabled }, headers: changeHeaders(change) }));
  }
}
