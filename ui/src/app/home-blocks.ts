import { SearchQuery } from './api';
import { Profile } from './profile';

// The blocks of the Home page per profile (UX plan section 5.1, ADR 0064). The role decides Home in this version; a
// person adds to it by starring dashboards and saved searches. No page editor. No Angular here, so the unit tests
// need no page.

/**
 * The blocks of Home. Each one is one question, a short list or table, and a link to the full page.
 *
 * Security (U6, `home-security.ts`): `feeds` (the line of the feeds, a Banner when one is late; no heading),
 * `exposure` (the counts of the Vulnerabilities page as tiles), `services` ("Business services at risk") and `trend`
 * ("Open exposures over time"). Home has "Print" when it shows `exposure`.
 *
 * Editor (U7, `home-editor.ts`): `attention` (the tiles of the person's items and "Needs your action", from
 * `GET /home/attention`) and `changes` ("Recent changes to your items", from `GET /home/changes`). Like `mine`, they
 * are only for a person who signed in.
 *
 * Data care (U15, `todo.ts`): `todo` (the "To do" counts as a row of number links, from `GET /home/todo`), `runs`
 * ("Runs that need you": waiting for approval, held by the safety stop, failed) and `silent` ("Sources with no recent
 * successful run"). Administrator (U15): the Data care blocks, then `platform` (`home-platform.ts`: failed jobs of the
 * last 24 hours, feeds late or in error).
 */
export type HomeBlock =
  | 'mine'
  | 'dashboards'
  | 'searches'
  | 'quality'
  | 'feeds'
  | 'exposure'
  | 'services'
  | 'trend'
  | 'attention'
  | 'changes'
  | 'todo'
  | 'runs'
  | 'silent'
  | 'platform';

/** The Editor blocks, in their order (UX plan section 5.1). */
export const EDITOR_BLOCKS: readonly HomeBlock[] = ['attention', 'changes'];

/** The blocks that need a person who signed in (with sign-in off nobody is "me"). */
export const PERSON_BLOCKS: readonly HomeBlock[] = ['mine', 'attention', 'changes'];

/** The Data care blocks, in their order (UX plan section 5.1). */
export const DATA_CARE_BLOCKS: readonly HomeBlock[] = ['todo', 'runs', 'silent'];

/** The Security blocks, in their order (UX plan section 5.1). */
export const SECURITY_BLOCKS: readonly HomeBlock[] = ['feeds', 'exposure', 'services', 'trend'];

/**
 * The blocks of each profile, in their order. "My items" is in every profile of a person who signed in. "Everything"
 * (sign-in off) gets the other blocks of a reader: nobody signed in, so nobody is "me".
 */
export const HOME_BLOCKS: Readonly<Record<Profile, readonly HomeBlock[]>> = {
  editor: [...EDITOR_BLOCKS, 'mine', 'searches', 'dashboards'],
  security: [...SECURITY_BLOCKS, 'dashboards', 'mine', 'searches'],
  reader: ['dashboards', 'mine', 'quality', 'searches'],
  'data-care': [...DATA_CARE_BLOCKS, 'quality', 'mine', 'searches', 'dashboards'],
  administrator: [...DATA_CARE_BLOCKS, 'platform', 'quality', 'mine', 'searches', 'dashboards'],
  everything: ['dashboards', 'quality', 'searches'],
};

/** The blocks of a person with these profiles: those of each profile, in the order of the first that has them. */
export function homeBlocks(profiles: readonly Profile[]): readonly HomeBlock[] {
  const out: HomeBlock[] = [];
  for (const profile of profiles) {
    for (const block of HOME_BLOCKS[profile]) {
      if (!out.includes(block)) {
        out.push(block);
      }
    }
  }
  return out;
}

/** The rows of "Data quality by organization" on Home: the organizations with the most errors first. */
export const QUALITY_ROWS = 5;

/**
 * The search of the block "My items" (UX plan step U4): the items where the person who signed in, or one of their
 * teams, is the owner, the business owner, the technical owner or the support team (`me` in a contact test, migration
 * 0073). The block runs it through the search API and links to the search screen with it; it is no saved search.
 */
export const MY_ITEMS_QUERY: SearchQuery = {
  v: 1,
  where: {
    or: [
      { contact: 'owner', party: 'me' },
      { contact: 'business_owner', party: 'me' },
      { contact: 'technical_owner', party: 'me' },
      { contact: 'support_team', party: 'me' },
    ],
  },
  sort: [{ field: 'name', dir: 'asc' }],
};

/** The code of the seeded dashboard "Overview" (migration 0066), shown when no dashboard is starred. */
export const OVERVIEW = 'overview';
