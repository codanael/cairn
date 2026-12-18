// The tabs of the item page (UX plan step U11, section 5.3): which tab holds which section, which tab opens first,
// and which tabs show. The page (`ci-detail.ts`) draws each section only in its tab and in "All sections". This file
// is in the first download: keep it to data and small functions.

import { TabLink } from './ui/tabs';

export type ItemTab = 'overview' | 'relations' | 'security' | 'sources' | 'activity' | 'all';

const TABS: readonly ItemTab[] = ['overview', 'relations', 'security', 'sources', 'activity', 'all'];

const LABELS: Readonly<Record<ItemTab, string>> = {
  overview: 'Overview',
  relations: 'Relations',
  security: 'Security',
  sources: 'Sources',
  activity: 'Activity',
  all: 'All sections',
};

/** `security` → `Security`. */
export function tabLabel(tab: ItemTab): string {
  return LABELS[tab];
}

/**
 * The tab of each section of the page, by the `id` of the section (the fragment of the old links, `#contacts`).
 * "All sections" holds them all.
 */
export const SECTION_TAB: Readonly<Record<string, ItemTab>> = {
  attributes: 'overview',
  contacts: 'overview',
  relationships: 'relations',
  units: 'relations',
  addresses: 'relations',
  members: 'relations',
  impact: 'relations',
  'ci-components': 'relations',
  apis: 'relations',
  software: 'security',
  'ci-vulnerabilities': 'security',
  'ci-fixes': 'security',
  'ci-identifiers': 'sources',
  identifiers: 'sources',
  sources: 'sources',
  quality: 'sources',
  'linked-records': 'sources',
  notes: 'activity',
  links: 'activity',
  history: 'activity',
};

/**
 * The classes whose items never hold software: their page has no Security tab, unless the item has an open exposure.
 * A subclass gets the rule of its class.
 */
export const NO_SOFTWARE_CLASSES: readonly string[] = ['business_service', 'datacenter', 'room', 'rack', 'subnet', 'ip_address', 'ci_group'];

/** What the address asks: the `tab` key, the fragment (`#contacts`) and the `view` key of the impact. */
export interface TabAsked {
  readonly tab?: string | null;
  readonly fragment?: string | null;
  readonly view?: string | null;
}

/**
 * The tab to show. The `tab` key of the address first. Else an old fragment link opens the tab of its section, and
 * `?view=impact` opens Relations. Else the default: Overview, but "All sections" with sign-in off (open mode).
 */
export function tabToShow(asked: TabAsked, open: boolean): ItemTab {
  const tab = asked.tab as ItemTab | null | undefined;
  if (tab && TABS.includes(tab)) {
    return tab;
  }
  const fragment = asked.fragment ?? '';
  if (Object.hasOwn(SECTION_TAB, fragment)) {
    return open ? 'all' : SECTION_TAB[fragment];
  }
  if (asked.view === 'impact' || asked.view === 'dependencies') {
    return open ? 'all' : 'relations';
  }
  return open ? 'all' : 'overview';
}

/** Does the tab `shown` draw the section `section`? Its own tab and "All sections" do. */
export function tabHolds(shown: ItemTab, section: string): boolean {
  return shown === 'all' || SECTION_TAB[section] === shown;
}

/** What decides which tabs show and their counts. */
export interface TabFacts {
  /** The relationships of the item (a count that helps to decide). */
  readonly relations: number;
  /** The open exposures of the item, once read (a count that calls for action). */
  readonly exposures: number;
  /** May the class hold software (not in `NO_SOFTWARE_CLASSES`)? */
  readonly holdsSoftware: boolean;
  /** May the person change the item? A writer always has the Sources tab. */
  readonly writer: boolean;
  /** Has the Sources tab something for a reader (identifiers today)? */
  readonly hasSources: boolean;
}

/**
 * The tabs of the page, in order. Security shows when the class can hold software or the item has an exposure;
 * Sources always for a writer, for a reader only when it is not empty. The tab shown now is always there.
 */
export function itemTabs(facts: TabFacts, shown: ItemTab): TabLink[] {
  const wanted: Record<ItemTab, boolean> = {
    overview: true,
    relations: true,
    security: facts.holdsSoftware || facts.exposures > 0,
    sources: facts.writer || facts.hasSources,
    activity: true,
    all: true,
  };
  const counts: Partial<Record<ItemTab, number>> = { relations: facts.relations, security: facts.exposures };
  return TABS.filter((t) => wanted[t] || t === shown).map((t) => ({ key: t, label: LABELS[t], count: counts[t] || null }));
}
