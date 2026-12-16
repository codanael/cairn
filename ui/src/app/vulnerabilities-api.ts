import { Injectable } from '@angular/core';
import {
  CiVulnerabilities,
  Decision,
  DecisionCreate,
  DecisionPage,
  ExposedPage,
  Trend,
  VulnerabilityDetail,
  VulnerabilityPage,
} from './api';
import { ciVulnerabilities } from './api/sdk/ciVulnerabilities.gen';
import { decideVulnerability } from './api/sdk/decideVulnerability.gen';
import { listDecisions } from './api/sdk/listDecisions.gen';
import { listVulnerabilities } from './api/sdk/listVulnerabilities.gen';
import { revokeDecisions } from './api/sdk/revokeDecisions.gen';
import { vulnerabilityDetail } from './api/sdk/vulnerabilityDetail.gen';
import { vulnerabilityExposed } from './api/sdk/vulnerabilityExposed.gen';
import { vulnerabilityTrend } from './api/sdk/vulnerabilityTrend.gen';
import { Change, changeHeaders, unwrap } from './api.service';

/** Which exposures to show. */
export type ExposureState = 'open' | 'closed' | 'all';

/**
 * Which exposures, by the decision in force: `open` leaves out those decided not affected or false positive (the
 * default), `dismissed` keeps only those, `all` keeps every one.
 */
export type DecisionFilter = 'open' | 'dismissed' | 'all';

/** A query of the vulnerabilities of an item. */
export interface VulnerabilityQuery {
  dependencies?: boolean;
  state?: ExposureState;
  decision?: DecisionFilter;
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
  /** The organization scope of the top bar (UX plan step U18); the API adds the shared organizations. */
  scope?: readonly string[];
}

/** The key of a filter, to know when it changed (a page of one CVE or advisory reads its items again). */
export function filterKey(f: OrganizationFilter): string {
  return `${f.organization ?? ''}|${f.subOrganizations}|${(f.scope ?? []).join(',')}`;
}

/** A query of the ranked list. */
export interface RankedQuery extends OrganizationFilter {
  severity?: SeverityLevel;
  kev?: boolean;
  criticality?: Level;
  cls?: string;
  status?: ExposureStatus;
  decision?: DecisionFilter;
  /** Only those that reach a business service of at least this criticality. */
  service?: Level;
  /** Only the exposures with no decision in force. */
  undecided?: boolean;
  /** Only the exposures found on or after this day (UTC), `YYYY-MM-DD`. */
  openedSince?: string;
  /** Only the person's items (owner, business owner, technical owner or support team). */
  mine?: boolean;
  /** The EPSS score in this range, from 0 to 1. */
  epssMin?: number;
  epssMax?: number;
  /** Only those this feed names (its code). */
  feed?: string;
  q?: string;
  limit?: number;
  offset?: number;
}

/** A query of the decisions: of one vulnerability, of one item, or every one the user may read. */
export interface DecisionQuery {
  code?: string;
  ciId?: string;
  limit?: number;
  offset?: number;
}

/** The organization filter and the scope of the top bar as parameters of the API (also for the Patches pages). */
export function orgQuery(f: OrganizationFilter): { organization?: string; include_sub_organizations?: boolean; scope?: string[] } {
  return {
    ...(f.organization ? { organization: f.organization, include_sub_organizations: f.subOrganizations ?? true } : {}),
    ...(f.scope?.length ? { scope: [...f.scope] } : {}),
  };
}

/**
 * The calls about vulnerabilities: the exposures of an item, and of what it depends on (ADR 0042), the CVE pages:
 * the ranked list, one vulnerability and its exposed items (ADR 0043), and the decisions and the trend (ADR 0045). Only the item section and the CVE pages use
 * it, so it is not in the first download.
 */
@Injectable({ providedIn: 'root' })
export class VulnerabilitiesApi {
  /** The exposures of an item: open ones by default; with `dependencies`, also those of the items it depends on. */
  ciVulnerabilities(ciId: string, query: VulnerabilityQuery = {}): Promise<CiVulnerabilities> {
    const { dependencies = false, state = 'open', decision = 'open', limit = 100, offset = 0 } = query;
    return unwrap(() =>
      ciVulnerabilities({
        path: { ci_id: ciId },
        query: {
          state,
          limit,
          offset,
          ...(dependencies ? { include: 'dependencies' as const } : {}),
          ...(decision !== 'open' ? { decision } : {}),
        },
      }),
    );
  }

  /** The vulnerabilities of the items the user may read, ranked by business impact. */
  ranked(query: RankedQuery = {}): Promise<VulnerabilityPage> {
    const { severity, kev, criticality, cls, status, decision, service, undecided, openedSince, mine, epssMin, epssMax, feed, q, limit = 50, offset = 0 } = query;
    return unwrap(() =>
      listVulnerabilities({
        query: {
          ...orgQuery(query),
          ...(severity ? { severity } : {}),
          ...(kev ? { kev: true } : {}),
          ...(criticality ? { criticality } : {}),
          ...(cls ? { class: cls } : {}),
          ...(status && status !== 'all' ? { status } : {}),
          ...(decision && decision !== 'open' ? { decision } : {}),
          ...(service ? { service } : {}),
          ...(undecided ? { undecided: true } : {}),
          ...(openedSince ? { opened_since: openedSince } : {}),
          ...(mine ? { mine: true } : {}),
          ...(epssMin === undefined ? {} : { epss_min: epssMin }),
          ...(epssMax === undefined ? {} : { epss_max: epssMax }),
          ...(feed ? { feed } : {}),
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
  exposed(code: string, filter: OrganizationFilter = {}, limit = 50, offset = 0, decision: DecisionFilter = 'open'): Promise<ExposedPage> {
    return unwrap(() =>
      vulnerabilityExposed({ query: { id: code, ...orgQuery(filter), limit, offset, ...(decision !== 'open' ? { decision } : {}) } }),
    );
  }

  /** Record a decision on a vulnerability for one or more items. */
  decide(body: DecisionCreate, change: Change): Promise<Decision[]> {
    return unwrap(() => decideVulnerability({ body, headers: changeHeaders(change) }));
  }

  /** Revoke decisions: they stay in the history. */
  revoke(ids: number[], change: Change): Promise<Decision[]> {
    return unwrap(() => revokeDecisions({ body: { ids }, headers: changeHeaders(change) }));
  }

  /** The decisions the user may read, newest first: of one vulnerability, of one item, or all. */
  decisions(query: DecisionQuery = {}): Promise<DecisionPage> {
    const { code, ciId, limit = 50, offset = 0 } = query;
    return unwrap(() =>
      listDecisions({ query: { ...(code ? { id: code } : {}), ...(ciId ? { ci_id: ciId } : {}), limit, offset } }),
    );
  }

  /** The open exposures per day of the organizations the user may read (or the one chosen). */
  trend(filter: OrganizationFilter = {}, days = 90): Promise<Trend> {
    return unwrap(() => vulnerabilityTrend({ query: { ...orgQuery(filter), days } }));
  }
}
