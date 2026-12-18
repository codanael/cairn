import { Auth } from './auth';
import { mayReadApiLog } from './api-log-access';
import { Profile } from './profile';

// The Administration area (UX plan step U3, section 4.2): a second navigation for the set-up pages, opened from the
// link "Administration" at the bottom of the work navigation, and its index page `/administration`. This file is in
// the first download (the side navigation needs it): keep it to data and small checks, never import a page from here.
// Every page keeps its address; the area only gives the links another place.

/** The groups of the area, in their order. */
export const AREA_GROUPS = ['Data model', 'Sources', 'Quality', 'Access', 'System'] as const;
export type AreaGroup = (typeof AREA_GROUPS)[number];

/** The route of the index page of the area. */
export const AREA_ROUTE = 'administration';

export interface AreaItem {
  /** The name of the link in the area (the work navigation may use the old name, see `docs/design-system/layout.md`). */
  readonly label: string;
  /** The route, without the leading "/". */
  readonly route: string;
  readonly group: AreaGroup;
  /** One line on what the page is for, on the index page. */
  readonly about: string;
  /** The profiles whose area has this link: an administrator has all; Data care the parts of its work. */
  readonly profiles: readonly Profile[];
  /**
   * The page is also a daily page of the work navigation (Sources, Data quality): it opens there, and shows the
   * area navigation only when the person came from the area.
   */
  readonly work?: true;
  /** Only some people see the link; the route has the same check. */
  readonly maySee?: (auth: Pick<Auth, 'mode' | 'user'>) => boolean;
}

const DC: Profile = 'data-care';
const AD: Profile = 'administrator';

export const AREA_ITEMS: readonly AreaItem[] = [
  { label: 'Data model', route: 'data-model', group: 'Data model', profiles: [AD, DC], about: 'The classes of items, their attributes, and the relationship types and rules.' },
  { label: 'Lists', route: 'lists', group: 'Data model', profiles: [AD, DC], about: 'The values a list attribute may take.' },
  { label: 'Uniqueness rules', route: 'uniqueness-rules', group: 'Data model', profiles: [AD, DC], about: 'Attributes that two items of a class may not share.' },
  { label: 'Sources', route: 'sources', group: 'Sources', profiles: [AD, DC], work: true, about: 'The tools that send items to Cairn: add one, map its fields, plan its runs.' },
  { label: 'Identification rules', route: 'identification-rules', group: 'Sources', profiles: [AD, DC], about: 'How a record of a source finds its item.' },
  { label: 'Which source wins', route: 'recon-rules', group: 'Sources', profiles: [AD, DC], about: 'Which source sets a field when sources give different values.' },
  { label: 'Feeds', route: 'feeds', group: 'Sources', profiles: [AD, DC], about: 'The vulnerability feeds: on or off, and their last imports.' },
  { label: 'Data quality rules', route: 'quality', group: 'Quality', profiles: [AD, DC], work: true, about: 'The checks that find missing or wrong data.' },
  { label: 'Access by organization', route: 'access', group: 'Access', profiles: [AD], about: 'Give a person or a team access: who may change the items of which organization.' },
  { label: 'Rights by role', route: 'rights', group: 'Access', profiles: [AD], about: 'What each role may do on the items of each class.' },
  { label: 'API log', route: 'api-log', group: 'Access', profiles: [AD], maySee: mayReadApiLog, about: 'Every call of the API: who made it, when, and its result.' },
  { label: 'Jobs', route: 'jobs', group: 'System', profiles: [AD, DC], about: 'The work Cairn does in the background and its schedules; the jobs that failed or are late first.' },
  { label: 'Ticket tools', route: 'ticket-tools', group: 'System', profiles: [AD], about: 'The tools where your tickets live, and the address of a ticket in each.' },
  { label: 'Events', route: 'events', group: 'System', profiles: [AD], about: 'What happened to the items, newest first: the facts that webhooks and notifications will use.' },
  { label: 'Webhooks', route: 'webhooks', group: 'System', profiles: [AD], about: 'Addresses outside Cairn that get the events of an organization, signed, with their deliveries.' },
  { label: 'Triggers', route: 'triggers', group: 'System', profiles: [AD], about: 'Which events call a webhook, and for which items.' },
  { label: 'Alerts before a date', route: 'date-alerts', group: 'System', profiles: [AD], about: 'Tell people when the end of support or another date comes near.' },
  { label: 'Notification settings', route: 'notification-settings', group: 'System', profiles: [AD], about: 'The mail server and the webhook hosts the deployer set up, and your own emails.' },
];

/** Profiles that have the area: the link "Administration" is in their navigation. */
export function hasArea(profiles: readonly Profile[]): boolean {
  return profiles.some((p) => p === 'everything' || p === 'administrator' || p === 'data-care');
}

/**
 * The links of the area for this person: all they may see for an administrator, with "Everything" or "All pages", and
 * for a person whose profile has no area (they came by the address: a profile takes no right away); else the links
 * of their profiles.
 */
export function areaLinks(auth: Pick<Auth, 'mode' | 'user'>, profiles: readonly Profile[], allPages: boolean): readonly AreaItem[] {
  const all = allPages || !hasArea(profiles) || profiles.some((p) => p === 'everything' || p === 'administrator');
  return AREA_ITEMS.filter((i) => (!i.maySee || i.maySee(auth)) && (all || i.profiles.some((p) => profiles.includes(p))));
}

/** The route of a set-up page (a page of the area that is not also a daily page)? */
export function isSetUpRoute(route: string): boolean {
  return AREA_ITEMS.some((i) => i.route === route && !i.work);
}

/** The path of a URL, without the leading "/", query or fragment. */
export function pathOf(url: string): string {
  return url.replace(/[?#].*$/, '').replace(/^\/+|\/+$/g, '');
}

/** The link of the area for this path (also on a page under it), among `items`. */
export function areaItemAt(path: string, items: readonly AreaItem[] = AREA_ITEMS): AreaItem | undefined {
  return items.find((i) => path === i.route || path.startsWith(i.route + '/'));
}
