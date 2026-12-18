# ADR 0064: Views by role

- Status: proposed
- Date: 2026-12-12

Number: 0062 may be taken by a step of phase 6 in review, and 0063 is
taken, so this ADR takes 0064.

## Context

Every person sees the same 31 links in the side navigation, the same start
page and the same item page. A security analyst who only reads sees
"Identification rules" and "Jobs". An application owner must look for the
pages of their daily work among set-up pages. The UX plan (steps U1 to U19)
gives each kind of user a simpler view, without removing any page.

Cairn has six roles (ADR 0007): `product-owner`, `rssi`, `risk-manager`,
`it-manager`, `importer`, `admin`. The rights come from these roles, the
rights by class (ADR 0013) and the grants on organizations (ADR 0017). The
API checks them on every call.

## Decision

- **A profile comes from the roles.** The UI derives a profile from the
  roles of the person (`ui/src/app/profile.ts`):

  | Profile | Roles |
  | --- | --- |
  | Editor | `product-owner`, `operator` (ADR 0066) |
  | Security | `rssi`, `risk-manager` |
  | Reader | `it-manager` |
  | Data care | `importer` |
  | Administrator | `admin` |
  | Everything | sign-in off (open mode) |

- **A profile only sets defaults.** Today it sets the navigation. Later
  steps add the Home page and the default view of lists. A profile gives
  no right and removes no right. A page that is not in a profile still
  opens from its address, a link or "All pages". The API still decides
  what a person may read and change.
- **Several roles: the union.** A person with two roles gets both
  profiles: the links of both.
- **Open mode gives "Everything".** With sign-in off there are no roles,
  so nothing is tailored: the person sees the full navigation, as before.
  The old tests run in open mode and keep the screens they know.
- **No known role: "Everything".** A role list with no Cairn role does not
  reach the pages ("You have no role in Cairn"); if it ever did, the person
  would get the full navigation, never an empty one.
- **"All pages" gives everything back.** A switch at the bottom of the
  navigation shows the full navigation of today (every link the person may
  see). It is kept in the browser by `ui/src/app/ui/prefs.ts`, only when
  the person uses it. It is off by default.
- **The page shown always has its link.** A person who opens a page by a
  link or an address sees its link in the navigation, marked current, even
  when the profile does not list it.
- **The profile is computed in the browser.** No API, no migration, no
  stored setting. `GET /me` already gives the roles.

## Consequences

- Each navigation link in `ui/src/app/nav-items.ts` lists the profiles
  that see it. A new page must say its profiles.
- Tests that sign in with a role see the short navigation. Tests that need
  a page outside the profile open it by its address or turn "All pages" on.
- The navigation is shorter for every role except Administrator, who keeps
  all set-up pages until the Administration area (step U3) moves them.
- If the roles change later (for example a role for infrastructure
  engineers, question 2 of the UX plan), only the table of
  `profile.ts` changes.

## Other options

- **A profile chosen by the person, stored on the server.** More freedom,
  but a new setting, an API and a migration, for little gain: "All pages"
  already covers the person who wants more.
- **Hide pages the person may not use.** That mixes views and rights. The
  rights stay in the API; the UI only hides what would be refused, as
  before ("Import" for readers, "API log").
