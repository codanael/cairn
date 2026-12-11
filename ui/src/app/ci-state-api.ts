import { Injectable } from '@angular/core';
import { CiState } from './api';
import { ciState } from './api/sdk/ciState.gen';
import { unwrap } from './api.service';

/**
 * The call of the page "Item at a date" (roadmap 6.5, ADR 0057), apart from ApiService so that its code stays in the
 * chunk of that page, loaded on first use.
 */
@Injectable({ providedIn: 'root' })
export class CiStateApi {
  /** The item as it was at `at` (ISO 8601, with its offset); now without it. 404 when it did not exist then. */
  state(id: string, at: string | null): Promise<CiState> {
    return unwrap(() => ciState({ path: { ci_id: id }, query: at ? { at } : {} }));
  }
}
