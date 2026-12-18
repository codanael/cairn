import { Auth, HOME_PAGE } from './auth';
import { AREA_ROUTE, hasArea, isSetUpRoute } from './admin-items';
import { mayReadApiLog } from './api-log-access';
import { Profile } from './profile';

// The links of the side navigation (docs/design-system/layout.md, "Navigation groups"). This file is in the first
// download: keep it to data and small checks, never import a page from here.

/** The groups of the side navigation, in their order. The first links have no group (no heading). */
export const NAV_GROUPS = ['Inventory', 'Security', 'People', 'Reports', 'Sources', 'Administration'] as const;
export type NavGroup = (typeof NAV_GROUPS)[number];

export interface NavItem {
  /** The name of the link, also the name tests and screen readers use. */
  readonly label: string;
  /** The route, without the leading "/" ('' is the item list). */
  readonly route: string;
  /** null: in the first, unnamed group. */
  readonly group: NavGroup | null;
  /** Other routes that belong to this page: the link is the current one there too (`aria-current="page"`). */
  readonly also?: readonly string[];
  /**
   * The profiles whose short navigation has this link (ADR 0064, UX plan section 4.1). "Everything" and the switch
   * "All pages" show every link. A profile gives no right: the route and the API decide. None: only with "All pages"
   * (a page that another page, such as To do, stands for).
   */
  readonly profiles: readonly Profile[];
  /** Only some people see the link; the route has the same check. */
  readonly maySee?: (auth: Pick<Auth, 'mode' | 'user' | 'canWrite'>) => boolean;
  /**
   * Another group in the short navigation of a profile (UX plan step U14: Software is under Security for the
   * Security profile). The full navigation ("Everything", "All pages") keeps `group`.
   */
  readonly groupFor?: Readonly<Partial<Record<Profile, NavGroup>>>;
}

// Short names for the table below.
const ED: Profile = 'editor';
const SE: Profile = 'security';
const RE: Profile = 'reader';
const DC: Profile = 'data-care';
const AD: Profile = 'administrator';

// Until later steps of the UX plan: "Search" goes with "Configuration items" (one Items page later, U9). "To do" (U15)
// stands for "Records to review", "Records to link" and "Duplicates" in the navigation of Data care and of an
// administrator: those pages have no profile, so they show with "All pages" (and on their own page), and To do links to
// them. Set-up pages (the Administration area of U3) are in the profile of an administrator, who finds them in that
// area (`workLinks`).
export const NAV_ITEMS: readonly NavItem[] = [
  { label: 'To do', route: 'todo', group: null, profiles: [DC, AD] },
  // The item page, the bulk pages and the deleted items are reached from the list: the list is current there.
  // "Deleted items" stays a link of the list (its tests find it there), so it is not a navigation link.
  { label: 'Configuration items', route: '', group: null, profiles: [ED, SE, RE, DC, AD], also: ['cis', 'bulk', 'deleted'] },
  { label: 'Search', route: 'search', group: null, profiles: [ED, SE, RE, DC, AD] },
  { label: 'Locations', route: 'locations', group: 'Inventory', profiles: [ED, RE, DC, AD] },
  { label: 'Software', route: 'software', group: 'Inventory', profiles: [SE, DC, AD], groupFor: { security: 'Security' } },
  { label: 'Product models', route: 'product-models', group: 'Inventory', profiles: [DC, AD] },
  { label: 'Duplicates', route: 'duplicates', group: 'Inventory', profiles: [] },
  { label: 'Templates', route: 'templates', group: 'Inventory', profiles: [ED, DC, AD] },
  { label: 'Vulnerabilities', route: 'vulnerabilities', group: 'Security', profiles: [ED, SE, RE] },
  { label: 'Patches', route: 'patches', group: 'Security', profiles: [ED, SE] },
  { label: 'Organizations', route: 'organizations', group: 'People', profiles: [ED, SE, RE, DC, AD] },
  { label: 'Teams', route: 'teams', group: 'People', profiles: [ED, SE, RE, DC, AD] },
  { label: 'People', route: 'people', group: 'People', profiles: [ED, SE, RE, DC, AD] },
  { label: 'Dashboards', route: 'dashboards', group: 'Reports', profiles: [ED, SE, RE, DC, AD] },
  { label: 'Saved searches', route: 'saved-searches', group: 'Reports', profiles: [SE, RE, DC, AD] },
  { label: 'Data quality', route: 'quality', group: 'Reports', profiles: [ED, RE, DC, AD] },
  { label: 'End of support', route: 'end-of-support', group: 'Reports', profiles: [ED, SE, RE, DC, AD] },
  { label: 'Sources', route: 'sources', group: 'Sources', profiles: [DC, AD] },
  { label: 'Sync runs', route: 'sync-runs', group: 'Sources', profiles: [DC, AD] },
  { label: 'Records to review', route: 'sync-review', group: 'Sources', profiles: [] },
  { label: 'Records to link', route: 'records-to-link', group: 'Sources', profiles: [] },
  { label: 'Identification rules', route: 'identification-rules', group: 'Sources', profiles: [AD] },
  { label: 'Which source wins', route: 'recon-rules', group: 'Sources', profiles: [AD] },
  // A set-up page (UX plan step U14): with the sources, as in the Administration area; not a daily Security page.
  { label: 'Feeds', route: 'feeds', group: 'Sources', profiles: [AD] },
  // One entry (UX plan step U16): its first step asks what the file is; the two imports keep their addresses.
  { label: 'Import', route: 'import/start', group: 'Sources', profiles: [ED, DC, AD], maySee: (auth) => auth.canWrite(), also: ['import'] },
  { label: 'Data model', route: 'data-model', group: 'Administration', profiles: [AD] },
  { label: 'Lists', route: 'lists', group: 'Administration', profiles: [AD] },
  { label: 'Uniqueness rules', route: 'uniqueness-rules', group: 'Administration', profiles: [AD] },
  { label: 'Rights', route: 'rights', group: 'Administration', profiles: [AD] },
  { label: 'Access', route: 'access', group: 'Administration', profiles: [AD] },
  { label: 'Jobs', route: 'jobs', group: 'Administration', profiles: [AD] },
  { label: 'API log', route: 'api-log', group: 'Administration', profiles: [AD], maySee: mayReadApiLog },
  { label: 'Ticket tools', route: 'ticket-tools', group: 'Administration', profiles: [AD] },
  { label: 'Events', route: 'events', group: 'Administration', profiles: [AD] },
  { label: 'Webhooks', route: 'webhooks', group: 'Administration', profiles: [AD] },
  { label: 'Triggers', route: 'triggers', group: 'Administration', profiles: [AD] },
  { label: 'Alerts before a date', route: 'date-alerts', group: 'Administration', profiles: [AD] },
  // Phase 7 step 8 (ADR 0074): the channels for an administrator; every person reaches their own email settings from
  // the bell panel and the page Notifications.
  { label: 'Notification settings', route: 'notification-settings', group: 'Administration', profiles: [AD] },
];

/**
 * The links of the navigation for these profiles: every link the person may see when a profile is "everything" or
 * `allPages` is on; else the links of their profiles. The link of the page shown (`current`) is always there.
 */
export function navLinks(
  auth: Pick<Auth, 'mode' | 'user' | 'canWrite'>,
  profiles: readonly Profile[],
  allPages: boolean,
  current?: NavItem,
): readonly NavItem[] {
  const all = allPages || profiles.includes('everything');
  return NAV_ITEMS.filter(
    (i) => (!i.maySee || i.maySee(auth)) && (all || i === current || i.profiles.some((p) => profiles.includes(p))),
  );
}

/**
 * The links of the work navigation: those of `navLinks`, but a person who has the Administration area (UX plan
 * step U3, `admin-items.ts`) finds the set-up pages there, not here, as long as the navigation follows their profile.
 * With "Everything" or "All pages" the work navigation is the full one of today.
 */
export function workLinks(
  auth: Pick<Auth, 'mode' | 'user' | 'canWrite'>,
  profiles: readonly Profile[],
  allPages: boolean,
  current?: NavItem,
): readonly NavItem[] {
  const links = navLinks(auth, profiles, allPages, current);
  if (allPages || profiles.includes('everything') || !hasArea(profiles)) {
    return links;
  }
  return links.filter((i) => i === current || !isSetUpRoute(i.route));
}

/**
 * The group of a link in the navigation of these profiles: `groupFor` when every profile of the person that has the
 * link puts it in the same other group (a person with Security and Data care keeps Software under Inventory), else
 * `group`. The full navigation ("Everything", "All pages") always uses `group`.
 */
export function groupOf(item: NavItem, profiles: readonly Profile[], allPages: boolean): NavGroup | null {
  if (allPages || profiles.includes('everything') || !item.groupFor) {
    return item.group;
  }
  const groups = new Set(profiles.filter((p) => item.profiles.includes(p)).map((p) => item.groupFor?.[p] ?? item.group));
  return groups.size === 1 ? [...groups][0] : item.group;
}

/**
 * Routes that no link of the work navigation stands for: the sign-in pages, "Page not found", the index page of the
 * Administration area (the link "Administration" at the bottom of the navigation opens it), and Home (its own link at
 * the top of the navigation, for a person who signed in: `ui/side-nav.ts`), and Notifications (the bell of the top bar
 * opens it, for a person who signed in: `bell-button.ts`, ADR 0073).
 */
export const NOT_IN_NAV: readonly string[] = ['signed-in', 'signed-out', '**', AREA_ROUTE, HOME_PAGE, 'notifications'];

function under(path: string, route: string): boolean {
  return path === route || path.startsWith(route + '/');
}

/** Does this link stand for the page at `path` (without the leading "/", query or fragment)? */
export function isCurrent(item: NavItem, path: string): boolean {
  // The item list is '': only the list itself, not every page.
  if (item.route === '' ? path === '' : under(path, item.route)) {
    return true;
  }
  return (item.also ?? []).some((a) => under(path, a));
}

/** The link of the page at this URL, if any. */
export function currentItem(url: string, items: readonly NavItem[] = NAV_ITEMS): NavItem | undefined {
  const path = url.replace(/[?#].*$/, '').replace(/^\/+|\/+$/g, '');
  return items.find((item) => isCurrent(item, path));
}
