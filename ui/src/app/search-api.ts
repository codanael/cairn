import { Injectable } from '@angular/core';
import { FilterField, Metamodel, QueryCheck, SearchPage, SearchQuery, checkQuery, filterFields, getMetamodel, searchCis } from './api';
import { unwrap } from './api.service';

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

  /** The classes, relationship types and rules: they give the ways an item can be linked. */
  metamodel(): Promise<Metamodel> {
    return unwrap(() => getMetamodel());
  }
}
