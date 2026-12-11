import { Injectable } from '@angular/core';
import {
  ClassLifecycleTransitions,
  DeletedCiPage,
  RestoreResult,
  classLifecycleTransitions,
  listDeletedCis,
  restoreCi,
  IdentifierKind,
  SubnetAddresses,
  subnetAddresses,
  listIdentifierKinds,
  ModelKinds,
  ProductModel,
  classModelKinds,
  listLookupLists,
  LookupList,
  listProductModels,
  Dependencies,
  Graph,
  Impact,
  ciGraph,
  dependencies,
  impact,
  CiCriticality,
  Contact,
  ContactRole,
  ContactVersion,
  PartyContact,
  addContact,
  ciContacts,
  ciCriticality,
  contactHistory,
  listContactRoles,
  personContacts,
  removeContact,
  teamContacts,
  AccessChange,
  Grant,
  GrantIn,
  MyOrganizations,
  ReadScope,
  WriteScope,
  createGrant,
  deleteGrant,
  getReadScope,
  getWriteScope,
  grantHistory,
  listGrants,
  myOrganizations,
  setReadScope,
  setWriteScope,
  updateGrant,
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
  Right,
  RightChange,
  RightsMatrix,
  Schedule,
  Version,
  ciRelationships,
  classAttributes,
  classRelationshipRules,
  clientConfig,
  createCi,
  createRelationship,
  deleteCi,
  deleteRelationship,
  getCi,
  history_,
  importCis,
  importRelationships,
  listApiCalls,
  listCis,
  listClasses,
  listJobs,
  listLifecycleStates,
  locationTree,
  listSchedules,
  me,
  myRights,
  Membership,
  MembershipIn,
  Organization,
  OrganizationDetail,
  OrganizationIn,
  OrganizationNode,
  OrganizationPatch,
  PartyVersion,
  Person,
  PersonDetail,
  PersonIn,
  PersonPage,
  PersonPatch,
  Team,
  TeamDetail,
  TeamIn,
  TeamPage,
  TeamPatch,
  addTeamMember,
  createOrganization,
  createPerson,
  createTeam,
  deactivateOrganization,
  deactivatePerson,
  deactivateTeam,
  getOrganization,
  getPerson,
  getTeam,
  listPeople,
  listTeams,
  organizationTree,
  partyHistory,
  removeTeamMember,
  updateOrganization,
  updatePerson,
  updateTeam,
  updateTeamMember,
  rightsHistory,
  getRights,
  setRights,
  runSchedule,
  updateCi,
  updateRelationship,
  updateSchedule,
} from './api';
import { client } from './api/client.gen';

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

/** Run a call of the generated client and turn any failure into an ApiError. */
export async function unwrap<T>(run: () => Promise<Reply<T>>): Promise<T> {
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

  /** Every grant, or those of one person or team. */
  grants(partyId?: string): Promise<Grant[]> {
    return unwrap(() => listGrants({ query: partyId ? { party_id: partyId } : {} }));
  }

  /** Give a person, a team or a machine client access to an organization (administrators only). */
  createGrant(body: GrantIn, change: Change): Promise<Grant> {
    return unwrap(() => createGrant({ body, headers: changeHeaders(change) }));
  }

  /** Change the level of a grant; `rowVersion` is the one read: 409 if it changed since. */
  setGrantLevel(id: string, level: Grant['level'], rowVersion: number, change: Change): Promise<Grant> {
    return unwrap(() => updateGrant({ path: { grant_id: id }, body: { level, row_version: rowVersion }, headers: changeHeaders(change) }));
  }

  removeGrant(id: string, change: Change): Promise<void> {
    return unwrap(() => deleteGrant({ path: { grant_id: id }, headers: changeHeaders(change) })).then(() => undefined);
  }

  /** The latest changes of grants and of the check, newest first. */
  grantHistory(limit = 20): Promise<AccessChange[]> {
    return unwrap(() => grantHistory({ query: { limit } }));
  }

  /** Whether writes are checked against the grants. */
  writeScope(): Promise<WriteScope> {
    return unwrap(() => getWriteScope());
  }

  setWriteScope(checked: boolean, change: Change): Promise<WriteScope> {
    return unwrap(() => setWriteScope({ body: { checked }, headers: changeHeaders(change) }));
  }

  /** Whether reads are limited to the organizations of the caller (ADR 0017, step 3). */
  readScope(): Promise<ReadScope> {
    return unwrap(() => getReadScope());
  }

  setReadScope(checked: boolean, change: Change): Promise<ReadScope> {
    return unwrap(() => setReadScope({ body: { checked }, headers: changeHeaders(change) }));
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

  /** The rights of every role on every class. */
  rights(): Promise<RightsMatrix> {
    return unwrap(() => getRights());
  }

  /** Replace the stored rights (administrators only); `version` is the one read: 409 if they changed since. */
  setRights(rules: Right[], version: number, change: Change): Promise<RightsMatrix> {
    return unwrap(() => setRights({ body: { rules, version }, headers: changeHeaders(change) }));
  }

  /** The latest changes of rights, newest first. */
  rightsHistory(limit = 20): Promise<RightChange[]> {
    return unwrap(() => rightsHistory({ query: { limit } }));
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

  /** Every item impacted if this one fails, nearest first. */
  impact(id: string): Promise<Impact> {
    return unwrap(() => impact({ path: { ci_id: id } }));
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

  /** The items a person (with their teams) or a team has a role on. */
  partyContacts(kind: 'person' | 'team', id: string): Promise<PartyContact[]> {
    return kind === 'person'
      ? unwrap(() => personContacts({ path: { person_id: id }, query: { include_teams: true } }))
      : unwrap(() => teamContacts({ path: { team_id: id } }));
  }

  /** Every place (site, building, room, datacenter), depth first. */
  locationTree(): Promise<LocationNode[]> {
    return unwrap(() => locationTree());
  }

  /** Every organization, depth first. */
  organizationTree(includeInactive = false): Promise<OrganizationNode[]> {
    return unwrap(() => organizationTree({ query: { include_inactive: includeInactive } }));
  }

  getOrganization(id: string): Promise<OrganizationDetail> {
    return unwrap(() => getOrganization({ path: { organization_id: id } }));
  }

  createOrganization(body: OrganizationIn, change: Change): Promise<Organization> {
    return unwrap(() => createOrganization({ body, headers: changeHeaders(change) }));
  }

  updateOrganization(id: string, body: OrganizationPatch, change: Change): Promise<Organization> {
    return unwrap(() => updateOrganization({ path: { organization_id: id }, body, headers: changeHeaders(change) }));
  }

  deactivateOrganization(id: string, change: Change): Promise<void> {
    return unwrap(() => deactivateOrganization({ path: { organization_id: id }, headers: changeHeaders(change) })).then(() => undefined);
  }

  listTeams(query: PartyQuery): Promise<TeamPage> {
    return unwrap(() => listTeams({ query }));
  }

  getTeam(id: string): Promise<TeamDetail> {
    return unwrap(() => getTeam({ path: { team_id: id } }));
  }

  createTeam(body: TeamIn, change: Change): Promise<Team> {
    return unwrap(() => createTeam({ body, headers: changeHeaders(change) }));
  }

  updateTeam(id: string, body: TeamPatch, change: Change): Promise<Team> {
    return unwrap(() => updateTeam({ path: { team_id: id }, body, headers: changeHeaders(change) }));
  }

  deactivateTeam(id: string, change: Change): Promise<void> {
    return unwrap(() => deactivateTeam({ path: { team_id: id }, headers: changeHeaders(change) })).then(() => undefined);
  }

  addTeamMember(teamId: string, body: MembershipIn, change: Change): Promise<Membership> {
    return unwrap(() => addTeamMember({ path: { team_id: teamId }, body, headers: changeHeaders(change) }));
  }

  setTeamRole(teamId: string, personId: string, role: Membership['role'], rowVersion: number, change: Change): Promise<Membership> {
    return unwrap(() =>
      updateTeamMember({
        path: { team_id: teamId, person_id: personId },
        body: { role, row_version: rowVersion },
        headers: changeHeaders(change),
      }),
    );
  }

  removeTeamMember(teamId: string, personId: string, change: Change): Promise<void> {
    return unwrap(() =>
      removeTeamMember({ path: { team_id: teamId, person_id: personId }, headers: changeHeaders(change) }),
    ).then(() => undefined);
  }

  listPeople(query: PartyQuery): Promise<PersonPage> {
    return unwrap(() => listPeople({ query }));
  }

  getPerson(id: string): Promise<PersonDetail> {
    return unwrap(() => getPerson({ path: { person_id: id } }));
  }

  createPerson(body: PersonIn, change: Change): Promise<Person> {
    return unwrap(() => createPerson({ body, headers: changeHeaders(change) }));
  }

  updatePerson(id: string, body: PersonPatch, change: Change): Promise<Person> {
    return unwrap(() => updatePerson({ path: { person_id: id }, body, headers: changeHeaders(change) }));
  }

  deactivatePerson(id: string, change: Change): Promise<void> {
    return unwrap(() => deactivatePerson({ path: { person_id: id }, headers: changeHeaders(change) })).then(() => undefined);
  }

  /** Versions of an organization, team or person and of its memberships, oldest first. */
  partyHistory(id: string): Promise<PartyVersion[]> {
    return unwrap(() => partyHistory({ path: { party_id: id } }));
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
