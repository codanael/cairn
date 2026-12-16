import { Injectable } from '@angular/core';
import { RankedVulnerability } from './api';
import { listVulnerabilities } from './api/sdk/listVulnerabilities.gen';
import { unwrap } from './api.service';

/**
 * The one call of "Find an item" that ApiService has not: the vulnerabilities whose id starts with the words. Apart,
 * so that it stays in the chunk of the suggestions (loaded in a `@defer` block), not in the first download.
 */
@Injectable({ providedIn: 'root' })
export class FindApi {
  /** The vulnerabilities of the items the person may read whose id, alias or summary has these words. */
  async cves(q: string, limit: number): Promise<readonly RankedVulnerability[]> {
    const page = await unwrap(() => listVulnerabilities({ query: { q, limit, offset: 0 } }));
    return page.items;
  }
}
