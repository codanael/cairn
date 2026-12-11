import { Injectable } from '@angular/core';
import { CiFixes, PatchItems, PatchPage } from './api';
import { ciFixes } from './api/sdk/ciFixes.gen';
import { listPatches } from './api/sdk/listPatches.gen';
import { patchItems } from './api/sdk/patchItems.gen';
import { unwrap } from './api.service';
import { OrganizationFilter } from './vulnerabilities-api';

/** A query of the advisories the items miss. */
export interface PatchQuery extends OrganizationFilter {
  /** Only the advisories that fix this vulnerability. */
  vulnerability?: string;
  /** A part of the advisory id. */
  q?: string;
  limit?: number;
  offset?: number;
}

function orgQuery(f: OrganizationFilter): { organization?: string; include_sub_organizations?: boolean } {
  return f.organization ? { organization: f.organization, include_sub_organizations: f.subOrganizations ?? true } : {};
}

/**
 * The calls about fixes (ADR 0047): the fixes of an item, the advisories the items miss, and the items that miss one.
 * Only the item section, the CVE page and the Patches pages use it, so it is not in the first download.
 */
@Injectable({ providedIn: 'root' })
export class PatchesApi {
  /** The recommended upgrades of an item and the advisories it misses. */
  ciFixes(ciId: string): Promise<CiFixes> {
    return unwrap(() => ciFixes({ path: { ci_id: ciId } }));
  }

  /** The advisories that items the user may read miss. */
  patches(query: PatchQuery = {}): Promise<PatchPage> {
    const { vulnerability, q, limit = 50, offset = 0 } = query;
    return unwrap(() =>
      listPatches({
        query: {
          ...orgQuery(query),
          ...(vulnerability ? { vulnerability } : {}),
          ...(q?.trim() ? { q: q.trim() } : {}),
          limit,
          offset,
        },
      }),
    );
  }

  /** A page of the items the user may read that miss one advisory. */
  patchItems(code: string, filter: OrganizationFilter = {}, limit = 50, offset = 0): Promise<PatchItems> {
    return unwrap(() => patchItems({ query: { id: code, ...orgQuery(filter), limit, offset } }));
  }
}
