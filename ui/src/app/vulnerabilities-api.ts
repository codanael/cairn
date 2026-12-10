import { Injectable } from '@angular/core';
import {
  CiVulnerabilities,
  ExposedPage,
  VulnerabilityDetail,
  VulnerabilityPage,
  ciVulnerabilities,
  listVulnerabilities,
  vulnerabilityDetail,
  vulnerabilityExposed,
} from './api';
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

/** Which exposures of the CVE pages: every one, only those whose version is in a range, or only those to check. */
export type ExposureStatus = 'all' | 'affected' | 'to_check' | 'exact';
export type Level = 'critical' | 'high' | 'medium' | 'low';
export type SeverityLevel = Level | 'none';

/** The organization filter of the CVE pages. */
export interface OrganizationFilter {
  organization?: string;
  /** With `organization`: also its sub-organizations (the default). */
  subOrganizations?: boolean;
}

/** A query of the ranked list. */
export interface RankedQuery extends OrganizationFilter {
  severity?: SeverityLevel;
  kev?: boolean;
  criticality?: Level;
  cls?: string;
  status?: ExposureStatus;
  q?: string;
  limit?: number;
  offset?: number;
}

function orgQuery(f: OrganizationFilter): { organization?: string; include_sub_organizations?: boolean } {
  return f.organization ? { organization: f.organization, include_sub_organizations: f.subOrganizations ?? true } : {};
}

/**
 * The calls about vulnerabilities: the exposures of an item, and of what it depends on (ADR 0042), and the CVE pages:
 * the ranked list, one vulnerability and its exposed items (ADR 0043). Only the item section and the CVE pages use
 * it, so it is not in the first download.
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

  /** The vulnerabilities of the items the user may read, ranked by business impact. */
  ranked(query: RankedQuery = {}): Promise<VulnerabilityPage> {
    const { severity, kev, criticality, cls, status, q, limit = 50, offset = 0 } = query;
    return unwrap(() =>
      listVulnerabilities({
        query: {
          ...orgQuery(query),
          ...(severity ? { severity } : {}),
          ...(kev ? { kev: true } : {}),
          ...(criticality ? { criticality } : {}),
          ...(cls ? { class: cls } : {}),
          ...(status && status !== 'all' ? { status } : {}),
          ...(q?.trim() ? { q: q.trim() } : {}),
          limit,
          offset,
        },
      }),
    );
  }

  /** One vulnerability, by its CVE id or an alias. */
  detail(code: string, filter: OrganizationFilter = {}): Promise<VulnerabilityDetail> {
    return unwrap(() => vulnerabilityDetail({ query: { id: code, ...orgQuery(filter) } }));
  }

  /** A page of the items the user may read that have the vulnerability, highest reach first. */
  exposed(code: string, filter: OrganizationFilter = {}, limit = 50, offset = 0): Promise<ExposedPage> {
    return unwrap(() => vulnerabilityExposed({ query: { id: code, ...orgQuery(filter), limit, offset } }));
  }
}
