import { Injectable } from '@angular/core';
import { CiVulnerabilities, ciVulnerabilities } from './api';
import { unwrap } from './api.service';

/** Which exposures to show. */
export type ExposureState = 'open' | 'closed' | 'all';

/** A query of the vulnerabilities of an item. */
export interface VulnerabilityQuery {
  dependencies?: boolean;
  state?: ExposureState;
  limit?: number;
  offset?: number;
}

/**
 * The calls about vulnerabilities (ADR 0042): the exposures of an item, and of what it depends on. Only the section of
 * the item page uses it, so it is not in the first download.
 */
@Injectable({ providedIn: 'root' })
export class VulnerabilitiesApi {
  /** The exposures of an item: open ones by default; with `dependencies`, also those of the items it depends on. */
  ciVulnerabilities(ciId: string, query: VulnerabilityQuery = {}): Promise<CiVulnerabilities> {
    const { dependencies = false, state = 'open', limit = 100, offset = 0 } = query;
    return unwrap(() =>
      ciVulnerabilities({
        path: { ci_id: ciId },
        query: { state, limit, offset, ...(dependencies ? { include: 'dependencies' as const } : {}) },
      }),
    );
  }
}
