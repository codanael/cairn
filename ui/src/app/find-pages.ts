import { AREA_ITEMS, AREA_ROUTE, hasArea } from './admin-items';
import { Auth, HOME_PAGE } from './auth';
import { NAV_ITEMS } from './nav-items';
import { mayChangeParties } from './party';
import { Profile, profilesOf } from './profile';

// The pages and the actions that "Find an item" suggests (UX plan step U8, idea 7). Only the suggestions use this
// file, and they load in a `@defer` block: it is not in the first download.

/** The checks a page or an action needs from the sign-in. */
export type FindAuth = Pick<Auth, 'mode' | 'user' | 'canWrite'>;

/** A page or an action that "Find an item" may suggest. */
export interface FindTarget {
  /** What the suggestion says. */
  readonly label: string;
  /** Short words after the label: the group of the navigation of a page, or its name in the Administration area. */
  readonly detail: string;
  /** The address it opens, with the leading "/"; null for an action that opens no page (Print). */
  readonly url: string | null;
  /** All the words it is found by, in lower case: the label and other names. */
  readonly words: readonly string[];
  /** A page of the person's profile: it comes before the others. */
  readonly mine: boolean;
}

/** An action of "Find an item": its label, other words it is found by, its address and who may do it. */
interface Action {
  readonly label: string;
  readonly also: string;
  readonly url: string | null;
  readonly may: (auth: FindAuth) => boolean;
}

/** The actions, in their order. The check is the one of the route (`app.routes.ts`); the API still decides. */
const ACTIONS: readonly Action[] = [
  { label: 'New item', also: 'configuration item create add', url: '/cis/new', may: (auth) => auth.canWrite() },
  { label: 'Import a CSV file', also: 'upload', url: '/import/start', may: (auth) => auth.canWrite() },
  { label: 'New dashboard', also: 'create add', url: '/dashboards/new', may: () => true },
  { label: 'New person', also: 'people create add', url: '/people/new', may: mayChangeParties },
  { label: 'New team', also: 'create add', url: '/teams/new', may: mayChangeParties },
  { label: 'Print this page', also: '', url: null, may: () => true },
];

function wordsOf(...texts: string[]): string[] {
  return texts.join(' ').toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
}

function mineFor(profiles: readonly Profile[], of: readonly Profile[]): boolean {
  return profiles.includes('everything') || of.some((p) => profiles.includes(p));
}

/** The actions this person may do. */
export function findActions(auth: FindAuth): FindTarget[] {
  return ACTIONS.filter((a) => a.may(auth)).map((a) => ({ label: a.label, detail: '', url: a.url, words: wordsOf(a.label, a.also), mine: true }));
}

/**
 * The pages this person may open: every link of the navigation and of the Administration area whose check passes
 * (the same check as the route), so a rare page stays one step away when the navigation is short. The pages of the
 * person's profile come first. A page that an action opens (Import) is left to the action.
 */
export function findPages(auth: FindAuth): FindTarget[] {
  const profiles = profilesOf(auth.mode() === 'open' ? 'open' : 'oidc', auth.user()?.roles);
  const actions = new Set(findActions(auth).map((a) => a.url));
  const pages: FindTarget[] = [];
  if (auth.mode() === 'oidc') {
    pages.push({ label: 'Home', detail: '', url: `/${HOME_PAGE}`, words: wordsOf('Home start'), mine: true });
  }
  for (const item of NAV_ITEMS) {
    const url = `/${item.route}`;
    if ((item.maySee && !item.maySee(auth)) || actions.has(url)) {
      continue;
    }
    const area = AREA_ITEMS.find((a) => a.route === item.route);
    const other = area && area.label !== item.label ? area.label : '';
    const mine = mineFor(profiles, item.profiles) || (area !== undefined && hasArea(profiles) && mineFor(profiles, area.profiles));
    pages.push({ label: item.label, detail: other || (item.group ?? ''), url, words: wordsOf(item.label, other), mine });
  }
  pages.push({ label: 'Administration', detail: '', url: `/${AREA_ROUTE}`, words: wordsOf('Administration set up'), mine: hasArea(profiles) });
  return [...pages.filter((p) => p.mine), ...pages.filter((p) => !p.mine)];
}

/** The words typed, in lower case, cut at spaces and signs. */
export function typedWords(text: string): string[] {
  return wordsOf(text);
}

/** Does every typed word start one of the words of this page or action? */
export function matches(target: FindTarget, typed: readonly string[]): boolean {
  return typed.length > 0 && typed.every((t) => target.words.some((w) => w.startsWith(t)));
}

/** The text of a CVE id ("cve-2021-44228" too), in capitals; null for other words. */
export function cveId(text: string): string | null {
  const m = /^\s*cve-(\d{4})-(\d{4,7})\s*$/i.exec(text);
  return m ? `CVE-${m[1]}-${m[2]}` : null;
}

/** The start of a CVE id ("CVE-2021-4"): the vulnerabilities are asked for. */
export function cvePrefix(text: string): boolean {
  return /^\s*cve-\d{4}-\d+\s*$/i.test(text);
}
