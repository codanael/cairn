import { Injectable } from '@angular/core';
import { BulkDeleted, DeletePreview, SearchQuery } from './api';
import { bulkDeleteCis } from './api/sdk/bulkDeleteCis.gen';
import { deletePreview } from './api/sdk/deletePreview.gen';
import { Change, changeHeaders, unwrap } from './api.service';

/** The most items one bulk call changes. */
export const BULK_MAX = 2000;
/** The key of the history state that carries the items chosen on the search page to the page "Delete items". */
export const BULK_STATE = 'cairnBulk';

/** The items of a bulk change: the ticked ids, or every result of a query of the search. */
export type BulkTarget = { ids: string[] } | { query: SearchQuery };

/**
 * The calls of the delete preview and of the bulk delete (roadmap 6.7, ADR 0060), apart from ApiService so that their
 * code stays in the chunks loaded on first use: the page "Delete items" and the preview of the item page.
 */
@Injectable({ providedIn: 'root' })
export class BulkApi {
  /** What deleting one item will do. Nothing is written. */
  ciPreview(id: string): Promise<DeletePreview> {
    return unwrap(() => deletePreview({ path: { ci_id: id } }));
  }

  /** What deleting the items will do, with the items the user may not delete. Nothing is written. */
  preview(target: BulkTarget): Promise<DeletePreview> {
    return unwrap(() => bulkDeleteCis({ body: target })) as Promise<DeletePreview>;
  }

  /**
   * Delete the items of the preview, all or none, in one change set with the reason. 409 when the items changed since
   * the preview, 403 when one may not be deleted.
   */
  apply(target: BulkTarget, preview: DeletePreview, change: Change): Promise<BulkDeleted> {
    const body = { ...target, expected_count: preview.count, expected_token: preview.token };
    return unwrap(() => bulkDeleteCis({ body, query: { apply: true }, headers: changeHeaders(change) })) as Promise<BulkDeleted>;
  }
}
