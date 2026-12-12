import { Profile } from './profile';

// The blocks of the Home page per profile (UX plan section 5.1, ADR 0064). The role decides Home in this version; a
// person adds to it by starring dashboards and saved searches. No page editor. No Angular here, so the unit tests
// need no page.

/**
 * The blocks of Home. Each one is one question, a short list or table, and a link to the full page.
 *
 * Later steps of the UX plan add their blocks here, and to the template of `home.ts`:
 * - Security (U6): the tiles, "Business services at risk", the line of the feeds, the trend;
 * - Editor (U7): the tiles of "Your items", "Needs your action", "Recent changes to your items";
 * - Data care (U15): the "To do" counts, "Runs that need you", "Sources with no recent successful run";
 * - Administrator (U15, U17): the Data care blocks, then "Platform".
 */
export type HomeBlock = 'dashboards' | 'searches' | 'quality';

/** The blocks of each profile, in their order. "Everything" (sign-in off) gets the blocks of a reader. */
export const HOME_BLOCKS: Readonly<Record<Profile, readonly HomeBlock[]>> = {
  editor: ['searches', 'dashboards'],
  security: ['dashboards', 'searches'],
  reader: ['dashboards', 'quality', 'searches'],
  'data-care': ['quality', 'searches', 'dashboards'],
  administrator: ['quality', 'searches', 'dashboards'],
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

/** The code of the shared search "My items" (migration 0073). */
export const MY_ITEMS = 'my-items';

/** The code of the seeded dashboard "Overview" (migration 0066), shown when no dashboard is starred. */
export const OVERVIEW = 'overview';
