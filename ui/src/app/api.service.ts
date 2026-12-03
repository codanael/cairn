import { Injectable } from '@angular/core';
import {
  Ci,
  CiClass,
  CiPage,
  CiRelationship,
  Version,
  ciRelationships,
  getCi,
  history_,
  listCis,
  listClasses,
} from './api';

/** An API call that failed. `status` is null when the server could not be reached at all. */
export class ApiError extends Error {
  constructor(
    readonly status: number | null,
    message: string,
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
  throw new ApiError(reply.response?.status ?? null, detail(reply.error));
}

export interface CiQuery {
  q?: string;
  class?: string;
  limit?: number;
  offset?: number;
}

/** Read-only access to the Cairn API (same origin). */
@Injectable({ providedIn: 'root' })
export class ApiService {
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
}
