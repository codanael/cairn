import { Injectable } from '@angular/core';
import { ExportCisData, FilterField, Metamodel, QueryCheck, SearchPage, SearchQuery } from './api';
import { checkQuery } from './api/sdk/checkQuery.gen';
import { exportCis } from './api/sdk/exportCis.gen';
import { filterFields } from './api/sdk/filterFields.gen';
import { getMetamodel } from './api/sdk/getMetamodel.gen';
import { searchCis } from './api/sdk/searchCis.gen';
import { ApiError, unwrap } from './api.service';
import { errorText } from './format';
import { placeError } from './search-query';
import { after } from './ui/later';

/** The options of an export: format, separator and headers (see `POST /exports/cis`). */
export type ExportOptions = NonNullable<ExportCisData['query']>;

/** A file to save, and its name. */
export interface ExportedFile {
  blob: Blob;
  name: string;
}

/**
 * The calls of the search page (roadmap 6.1, ADR 0052), apart from ApiService so that their code stays in the chunk of
 * that page, loaded on first use.
 */
@Injectable({ providedIn: 'root' })
export class SearchApi {
  /** A page of the items that match a query, among those the user may read. */
  search(query: SearchQuery, limit: number, offset: number): Promise<SearchPage> {
    return unwrap(() => searchCis({ body: { query, limit, offset } }));
  }

  /** The errors of a query, in words, each starting with its place in the query. */
  check(query: SearchQuery): Promise<QueryCheck> {
    return unwrap(() => checkQuery({ body: { query } }));
  }

  /** The fields a query on a class may use, with their operators and values. */
  fields(classCode: string): Promise<FilterField[]> {
    return unwrap(() => filterFields({ path: { code: classCode } }));
  }

  /**
   * The items that match a query as a file (CSV or Excel), among those the user may read, with the file name the
   * server gives. Through the generated `exportCis` (tests/test_ui_checks.py: no raw call of the client), so the same
   * sign-in handling (the bearer token, a 401) and the same errors through `unwrap`.
   */
  async exportFile(query: SearchQuery, options: ExportOptions): Promise<ExportedFile> {
    let name = '';
    const blob = await unwrap(async () => {
      const reply = await exportCis({ body: { query }, query: options, parseAs: 'blob' });
      name = /filename="([^"]+)"/.exec(reply.response?.headers.get('Content-Disposition') ?? '')?.[1] ?? '';
      return reply;
    });
    return { blob, name: name || `cairn-items.${options.format ?? 'csv'}` };
  }

  /** The classes, relationship types and rules: they give the ways an item can be linked. */
  metamodel(): Promise<Metamodel> {
    return unwrap(() => getMetamodel());
  }
}

/** Save a file the browser holds: a link to it with a file name, clicked once. */
export function saveFile(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.hidden = true;
  document.body.appendChild(link);
  link.click();
  link.remove();
  after(60_000, () => URL.revokeObjectURL(url));
}

/** The words of a refused call: the message of the engine (a 422 or a 503 names what to change), or a plain error. */
export function refusal(e: unknown, what: string): string {
  if (e instanceof ApiError && (e.status === 422 || e.status === 503)) {
    if (e.message) {
      return placeError(e.message, new Map()).message;
    }
    const body = e.body as { detail?: { msg?: string }[] } | null;
    const first = Array.isArray(body?.detail) ? body.detail[0]?.msg : undefined;
    return first ? `The search is not valid: ${first.replace(/^Value error, /, '')}.` : 'The search is not valid.';
  }
  return errorText(e instanceof ApiError ? e.status : null, what);
}
