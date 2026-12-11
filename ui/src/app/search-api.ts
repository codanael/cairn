import { Injectable } from '@angular/core';
import { ExportCisData, FilterField, Metamodel, QueryCheck, SearchPage, SearchQuery, checkQuery, filterFields, getMetamodel, searchCis } from './api';
import { client } from './api/client.gen';
import { unwrap } from './api.service';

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
   * server gives. The client itself, not the generated `exportCis`: a generated function lands in the first download,
   * and this is its only user. Same interceptors (the bearer token, a 401) and the same errors through `unwrap`.
   */
  async exportFile(query: SearchQuery, options: ExportOptions): Promise<ExportedFile> {
    let name = '';
    const blob = await unwrap(async () => {
      const reply = await client.post<{ 200: Blob }, unknown>({
        url: '/exports/cis',
        body: { query },
        query: options,
        parseAs: 'blob',
        headers: { 'Content-Type': 'application/json' },
      });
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
