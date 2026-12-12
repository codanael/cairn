import { Injectable } from '@angular/core';
import { BulkChanges, BulkUpdated, UpdatePreview } from './api';
import { bulkUpdateCis } from './api/sdk/bulkUpdateCis.gen';
import { Change, changeHeaders, unwrap } from './api.service';
import { BulkTarget } from './bulk-api';

/**
 * The calls of the bulk modify (roadmap 6.7, ADR 0060), apart from ApiService so that their code stays in the chunk
 * of the page "Change items", loaded on first use.
 */
@Injectable({ providedIn: 'root' })
export class BulkUpdateApi {
  /** Which items the change touches, from what to what, and which would be refused. Nothing is written. */
  preview(target: BulkTarget, changes: BulkChanges): Promise<UpdatePreview> {
    return unwrap(() => bulkUpdateCis({ body: { ...target, changes } })) as Promise<UpdatePreview>;
  }

  /**
   * Change the items of the preview, all or none, in one change set with the reason. 409 when the items changed since
   * the preview, 403 when one may not be changed, 422 when one cannot take a value.
   */
  apply(target: BulkTarget, changes: BulkChanges, preview: UpdatePreview, change: Change): Promise<BulkUpdated> {
    const body = { ...target, changes, expected_count: preview.count, expected_token: preview.token };
    return unwrap(() => bulkUpdateCis({ body, query: { apply: true }, headers: changeHeaders(change) })) as Promise<BulkUpdated>;
  }
}
