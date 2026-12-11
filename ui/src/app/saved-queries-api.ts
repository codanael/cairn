import { Injectable } from '@angular/core';
import { ExportSavedQueryData, SavedQuery, SavedQueryIn, SavedQueryList, SavedQueryPage, SavedQueryPatch } from './api';
import { addFavourite } from './api/sdk/addFavourite.gen';
import { deleteSavedQuery } from './api/sdk/deleteSavedQuery.gen';
import { exportSavedQuery } from './api/sdk/exportSavedQuery.gen';
import { getSavedQuery } from './api/sdk/getSavedQuery.gen';
import { listSavedQueries } from './api/sdk/listSavedQueries.gen';
import { removeFavourite } from './api/sdk/removeFavourite.gen';
import { runSavedQuery } from './api/sdk/runSavedQuery.gen';
import { saveQuery } from './api/sdk/saveQuery.gen';
import { updateSavedQuery } from './api/sdk/updateSavedQuery.gen';
import { Change, changeHeaders, unwrap } from './api.service';
import { ExportedFile } from './search-api';

/** The options of the file of a saved search (see `GET /saved-queries/{code}/export`). */
export type SavedExportOptions = NonNullable<ExportSavedQueryData['query']>;

/**
 * The calls of saved searches and stars (roadmap 6.3, ADR 0055), apart from ApiService so that their code stays in
 * the chunks of the pages that use them, loaded on first use. These writes are the person's own settings: every role
 * may make them, and the server checks who may share.
 */
@Injectable({ providedIn: 'root' })
export class SavedQueriesApi {
  /** The searches of the user and those shared with them; with `favourites`, only the starred ones, in order. */
  list(favourites = false, limit = 200): Promise<SavedQueryList> {
    return unwrap(() => listSavedQueries({ query: { favourites, limit } }));
  }

  get(code: string): Promise<SavedQuery> {
    return unwrap(() => getSavedQuery({ path: { code } }));
  }

  save(body: SavedQueryIn, change: Change): Promise<SavedQuery> {
    return unwrap(() => saveQuery({ body, headers: changeHeaders(change) }));
  }

  update(code: string, body: SavedQueryPatch, change: Change): Promise<SavedQuery> {
    return unwrap(() => updateSavedQuery({ path: { code }, body, headers: changeHeaders(change) }));
  }

  remove(code: string, change: Change): Promise<void> {
    return unwrap(() => deleteSavedQuery({ path: { code }, headers: changeHeaders(change) })).then(() => undefined);
  }

  /** A page of the items of the search now, among those the user may read. */
  run(code: string, limit: number, offset: number): Promise<SavedQueryPage> {
    return unwrap(() => runSavedQuery({ path: { code }, query: { limit, offset } }));
  }

  /** Add or remove the user's star; gives whether the search has it now. */
  async star(code: string, on: boolean, change: Change): Promise<boolean> {
    const call = on ? addFavourite : removeFavourite;
    const reply = await unwrap(() => call({ path: { code }, headers: changeHeaders(change) }));
    return reply.favourite;
  }

  /** The items of the search as a file, with the name the server gives. */
  async exportFile(code: string, options: SavedExportOptions): Promise<ExportedFile> {
    let name = '';
    const blob = await unwrap(async () => {
      const reply = await exportSavedQuery({ path: { code }, query: options, parseAs: 'blob' });
      name = /filename="([^"]+)"/.exec(reply.response?.headers.get('Content-Disposition') ?? '')?.[1] ?? '';
      return reply;
    });
    return { blob, name: name || `cairn-${code}.${options.format ?? 'csv'}` };
  }
}

/** Who sees a search, in words. */
export function sharedWith(q: Pick<SavedQuery, 'visibility' | 'organization'>): string {
  if (q.visibility === 'everyone') {
    return 'Everyone';
  }
  if (q.visibility === 'organization') {
    return q.organization?.name ?? 'An organization';
  }
  return 'Only the owner';
}
