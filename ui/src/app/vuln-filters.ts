import { Profile } from './profile';
import { DecisionFilter, ExposureStatus, Level, RankedQuery, SeverityLevel } from './vulnerabilities-api';

// The filters of the Vulnerabilities page as a triage list (UX plan step U14, section 5.5): four quick filters as
// plain toggles, the others behind "More filters", and the items the list is on (all those the person may read, or
// their own). Every filter is in the address, so a filtered list can be shared; this file reads it and writes it.

/** A query string, as `ActivatedRoute.queryParamMap` gives it. */
export interface Params {
  get(name: string): string | null;
}

/** A quick filter: its words, its key in the address and the value that turns it on. */
export interface QuickFilter {
  readonly id: 'kev' | 'service' | 'undecided' | 'new';
  readonly label: string;
  readonly key: string;
  readonly on: string;
  /** What it keeps, for the hint under the toggles. */
  readonly about: string;
}

/** The quick filters, in their order. `kev=yes` and the others are the keys of the address. */
export const QUICK_FILTERS: readonly QuickFilter[] = [
  { id: 'kev', label: 'Known exploited', key: 'kev', on: 'yes', about: 'in the CISA list of known exploited vulnerabilities' },
  { id: 'service', label: 'Reaches a critical service', key: 'service', on: 'critical', about: 'an exposed item is a critical business service or one depends on it' },
  { id: 'undecided', label: 'No decision yet', key: 'undecided', on: 'yes', about: 'exposures nobody decided on' },
  { id: 'new', label: 'New this week', key: 'new', on: 'week', about: 'exposures found in the last 7 days' },
];

/** The items the list is on: every item the person may read, or their own items ("My items" of Home). */
export type ItemsScope = 'all' | 'mine';

/**
 * The items of a bare address, from the profiles (UX plan section 5.5): "My items" for an editor, every item the
 * person may read for the others. Security reads all its organizations, so a person who is both gets every item.
 * With sign-in off there is no person: every item.
 */
export function defaultScope(profiles: readonly Profile[]): ItemsScope {
  return profiles.includes('editor') && !profiles.includes('security') ? 'mine' : 'all';
}

/** The items of the address (`items=mine` or `items=all`), else the default of the profile. */
export function scopeOf(params: Params, profiles: readonly Profile[]): ItemsScope {
  const value = params.get('items');
  return value === 'mine' || value === 'all' ? value : defaultScope(profiles);
}

/** Is this quick filter on in the address? */
export function quickOn(params: Params, f: QuickFilter): boolean {
  return params.get(f.key) === f.on;
}

const LEVELS: readonly Level[] = ['critical', 'high', 'medium', 'low'];
const SEVERITIES: readonly SeverityLevel[] = ['critical', 'high', 'medium', 'low', 'none'];
const FEED = /^[a-z][a-z0-9-]{1,49}$/;

/** A percentage of the address (`epss_min=10`), from 0 to 100; null when absent or not a number in that range. */
export function percentOf(value: string | null): number | null {
  if (value === null || value.trim() === '') return null;
  const n = Number(value);
  return Number.isFinite(n) && n >= 0 && n <= 100 ? n : null;
}

/** The filters behind "More filters", read from the address. */
export interface MoreFilters {
  organization: string;
  withSubs: boolean;
  severity: SeverityLevel | '';
  criticality: Level | '';
  status: ExposureStatus;
  decision: DecisionFilter;
  epssMin: number | null;
  epssMax: number | null;
  feed: string;
}

export function moreOf(params: Params): MoreFilters {
  const status = params.get('status');
  const decision = params.get('decision');
  const feed = params.get('feed') ?? '';
  return {
    organization: params.get('organization') ?? '',
    withSubs: params.get('sub') !== 'no',
    severity: SEVERITIES.find((l) => l === params.get('severity')) ?? '',
    criticality: LEVELS.find((l) => l === params.get('criticality')) ?? '',
    status: status === 'affected' || status === 'to_check' || status === 'exact' ? status : 'all',
    decision: decision === 'dismissed' || decision === 'all' ? decision : 'open',
    epssMin: percentOf(params.get('epss_min')),
    epssMax: percentOf(params.get('epss_max')),
    feed: FEED.test(feed) ? feed : '',
  };
}

/** How many filters behind "More filters" hold a choice: "More filters (2)". */
export function moreCount(m: MoreFilters): number {
  return [
    m.organization !== '',
    m.severity !== '',
    m.criticality !== '',
    m.status !== 'all',
    m.decision !== 'open',
    m.epssMin !== null,
    m.epssMax !== null,
    m.feed !== '',
  ].filter((x) => x).length;
}

/** The day a week before `today`, in UTC: `2026-12-09` for "New this week" on 2026-12-16. */
export function weekAgo(today: Date): string {
  const d = new Date(Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate() - 7));
  return d.toISOString().slice(0, 10);
}

/**
 * The query of the ranked list for this address (without the search words, the page and the size of a page). With
 * sign-in off (`signedIn` false) there is no person, so no "My items".
 */
export function rankedQueryOf(params: Params, profiles: readonly Profile[], today: Date, signedIn = true): RankedQuery {
  const m = moreOf(params);
  const on = (id: QuickFilter['id']) => QUICK_FILTERS.some((f) => f.id === id && quickOn(params, f));
  return {
    organization: m.organization || undefined,
    subOrganizations: m.withSubs,
    severity: m.severity || undefined,
    criticality: m.criticality || undefined,
    status: m.status,
    ...(m.decision === 'open' ? {} : { decision: m.decision }),
    ...(m.epssMin === null ? {} : { epssMin: m.epssMin / 100 }),
    ...(m.epssMax === null ? {} : { epssMax: m.epssMax / 100 }),
    ...(m.feed ? { feed: m.feed } : {}),
    kev: on('kev'),
    ...(on('service') ? { service: 'critical' as const } : {}),
    ...(on('undecided') ? { undecided: true } : {}),
    ...(on('new') ? { openedSince: weekAgo(today) } : {}),
    ...(signedIn && scopeOf(params, profiles) === 'mine' ? { mine: true } : {}),
  };
}

/** The keys of the address that the filters use: "Clear the filters" takes them away. */
export const FILTER_KEYS: readonly string[] = [
  'q',
  'organization',
  'sub',
  'severity',
  'criticality',
  'status',
  'decision',
  'epss_min',
  'epss_max',
  'feed',
  ...QUICK_FILTERS.map((f) => f.key),
];
