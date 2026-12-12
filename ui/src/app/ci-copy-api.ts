import { Injectable } from '@angular/core';
import { CiCopy, CiCopyIn } from './api';
import { copyCi } from './api/sdk/copyCi.gen';
import { getMetamodel } from './api/sdk/getMetamodel.gen';
import { Change, changeHeaders, unwrap } from './api.service';

/**
 * The calls of the page "Copy an item" (roadmap 6.7), apart from ApiService so that their code stays in the chunk of
 * that page, loaded on first use. The write still goes through `unwrap` and `changeHeaders` of api.service.ts.
 */
@Injectable({ providedIn: 'root' })
export class CiCopyApi {
  /** Make a copy of item `id`. */
  copy(id: string, body: CiCopyIn, change: Change): Promise<CiCopy> {
    return unwrap(() => copyCi({ path: { ci_id: id }, body, headers: changeHeaders(change) }));
  }

  /** The codes of the relationship types that mean the same in both directions (for example "is connected to"). */
  async symmetricTypes(): Promise<Set<string>> {
    const model = await unwrap(() => getMetamodel());
    return new Set(model.rel_types.filter((t) => t.is_symmetric).map((t) => t.code));
  }
}
