import { Injectable } from '@angular/core';
import {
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
  Me,
  Relationship,
  RelationshipIn,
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
  listSchedules,
  me,
  myRights,
  rightsHistory,
  getRights,
  setRights,
  runSchedule,
  updateCi,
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
  class?: string;
  limit?: number;
  offset?: number;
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
function changeHeaders(change: Change): Record<string, string> {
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

  deleteCi(id: string, change: Change): Promise<void> {
    return unwrap(() => deleteCi({ path: { ci_id: id }, headers: changeHeaders(change) })).then(() => undefined);
  }

  createRelationship(body: RelationshipIn, change: Change): Promise<Relationship> {
    return unwrap(() => createRelationship({ body, headers: changeHeaders(change) }));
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
