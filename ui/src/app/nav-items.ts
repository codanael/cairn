import { Auth } from './auth';
import { mayReadApiLog } from './api-log-access';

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
  /** Only some people see the link; the route has the same check. */
  readonly maySee?: (auth: Pick<Auth, 'mode' | 'user' | 'canWrite'>) => boolean;
}

export const NAV_ITEMS: readonly NavItem[] = [
  // The item page, the bulk pages and the deleted items are reached from the list: the list is current there.
  // "Deleted items" stays a link of the list (its tests find it there), so it is not a navigation link.
  { label: 'Configuration items', route: '', group: null, also: ['cis', 'bulk', 'deleted'] },
  { label: 'Search', route: 'search', group: null },
  { label: 'Locations', route: 'locations', group: 'Inventory' },
  { label: 'Software', route: 'software', group: 'Inventory' },
  { label: 'Product models', route: 'product-models', group: 'Inventory' },
  { label: 'Duplicates', route: 'duplicates', group: 'Inventory' },
  { label: 'Templates', route: 'templates', group: 'Inventory' },
  { label: 'Vulnerabilities', route: 'vulnerabilities', group: 'Security' },
  { label: 'Patches', route: 'patches', group: 'Security' },
  { label: 'Feeds', route: 'feeds', group: 'Security' },
  { label: 'Organizations', route: 'organizations', group: 'People' },
  { label: 'Teams', route: 'teams', group: 'People' },
  { label: 'People', route: 'people', group: 'People' },
  { label: 'Dashboards', route: 'dashboards', group: 'Reports' },
  { label: 'Saved searches', route: 'saved-searches', group: 'Reports' },
  { label: 'Data quality', route: 'quality', group: 'Reports' },
  { label: 'End of support', route: 'end-of-support', group: 'Reports' },
  { label: 'Sources', route: 'sources', group: 'Sources' },
  { label: 'Sync runs', route: 'sync-runs', group: 'Sources' },
  { label: 'Records to review', route: 'sync-review', group: 'Sources' },
  { label: 'Records to link', route: 'records-to-link', group: 'Sources' },
  { label: 'Identification rules', route: 'identification-rules', group: 'Sources' },
  { label: 'Which source wins', route: 'recon-rules', group: 'Sources' },
  { label: 'Import', route: 'import', group: 'Sources', maySee: (auth) => auth.canWrite() },
  { label: 'Data model', route: 'data-model', group: 'Administration' },
  { label: 'Lists', route: 'lists', group: 'Administration' },
  { label: 'Uniqueness rules', route: 'uniqueness-rules', group: 'Administration' },
  { label: 'Rights', route: 'rights', group: 'Administration' },
  { label: 'Access', route: 'access', group: 'Administration' },
  { label: 'Jobs', route: 'jobs', group: 'Administration' },
  { label: 'API log', route: 'api-log', group: 'Administration', maySee: mayReadApiLog },
];

/** Routes that no navigation link stands for: the sign-in pages and "Page not found". */
export const NOT_IN_NAV: readonly string[] = ['signed-in', 'signed-out', '**'];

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
