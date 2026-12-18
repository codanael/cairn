// The profile of a person: which views Cairn shows them first (ADR 0064). A profile only sets defaults (today the
// navigation; later the Home page and the default view of lists). It gives no right and takes none away: the API
// still decides. This file is in the first download: keep it to data and small functions.

/** The profiles, from the roles of the person. "everything" is the full product, as before profiles. */
export type Profile = 'editor' | 'security' | 'reader' | 'data-care' | 'administrator' | 'everything';

/** The profile of each Cairn role (ADR 0007; `operator`: ADR 0066). A role that is not here gives no profile. */
export const PROFILE_OF_ROLE: Readonly<Record<string, Profile>> = {
  'product-owner': 'editor',
  operator: 'editor',
  rssi: 'security',
  'risk-manager': 'security',
  'it-manager': 'reader',
  importer: 'data-care',
  admin: 'administrator',
};

/**
 * The profiles of a person. With sign-in off (open mode) there are no roles: "everything". A person with several
 * roles gets each of their profiles (the union of what they show). No known role: "everything", so nobody is left
 * with an empty navigation.
 */
export function profilesOf(mode: 'open' | 'oidc', roles: readonly string[] | null | undefined): readonly Profile[] {
  if (mode === 'open') {
    return ['everything'];
  }
  const found: Profile[] = [];
  for (const role of roles ?? []) {
    const profile = Object.hasOwn(PROFILE_OF_ROLE, role) ? PROFILE_OF_ROLE[role] : undefined;
    if (profile && !found.includes(profile)) {
      found.push(profile);
    }
  }
  return found.length > 0 ? found : ['everything'];
}
