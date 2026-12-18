import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { OrganizationNode, PartyVersion } from './api';
import { ApiError, ApiService } from './api.service';
import { Auth } from './auth';
import { saveErrorText } from './edit';
import { show } from './format';

/** Roles that may change organizations, teams and people (ADR 0015). The API decides; the UI only hides. */
export const PARTY_WRITER_ROLES: readonly string[] = ['admin', 'importer'];

/** True when the user may change organizations, teams and people: always with sign-in off. */
export function mayChangeParties(auth: Pick<Auth, 'mode' | 'user'>): boolean {
  return auth.mode() === 'open' || (auth.user()?.roles ?? []).some((r) => PARTY_WRITER_ROLES.includes(r));
}

/** Guard of the forms: other users go to the list of organizations. */
export const partyWriters: CanActivateFn = () => mayChangeParties(inject(Auth)) || inject(Router).parseUrl('/organizations');

// The tree view helpers are shared with the location tree (tree.ts); the organization pages import them from here.
export { initiallyExpanded, visibleRows } from './tree';
export type { TreeRow } from './tree';

/** An organization as a choice of a drop-down: its id and its name, indented by its depth. */
export interface OrganizationChoice {
  id: string;
  label: string;
  /** Its depth in the tree (0 for a root), when the choice comes from the tree. */
  depth?: number;
}

/**
 * The active organizations as choices, depth first, for the owner of a configuration item. Empty when they cannot be
 * read: the choice is then left out, and the API gives the default organization.
 */
export async function organizationChoices(api: Pick<ApiService, 'organizationTree'>): Promise<OrganizationChoice[]> {
  try {
    return organizationOptions((await api.organizationTree()).filter((n) => n.active));
  } catch {
    return [];
  }
}

/** Organizations as choices of a drop-down, indented by depth. */
export function organizationOptions(nodes: OrganizationNode[]): OrganizationChoice[] {
  return nodes.map((n) => ({ id: n.id, label: `${' '.repeat(n.depth)}${n.name}${n.active ? '' : ' (inactive)'}`, depth: n.depth }));
}

const FIELDS: Record<string, string> = {
  name: 'Name',
  parent_id: 'Belongs to',
  manager_id: 'Manager',
  email: 'Email',
  username: 'Account',
  keycloak_subject: 'Sign-in subject',
  external_id: 'Directory id',
  active: 'Active',
  role: 'Role',
  team_id: 'Team',
  person_id: 'Person',
  shared_read: 'Shared with every organization',
};
const HIDDEN = new Set(['id', 'kind', 'created_at']);

/** The new value of a change `[old, new]`. */
function lastOf(change: unknown): unknown {
  return Array.isArray(change) ? change[change.length - 1] : change;
}

function shown(field: string, value: unknown, refs: Record<string, string>): string {
  if (typeof value === 'boolean') {
    return value ? 'yes' : 'no';
  }
  if (typeof value === 'string' && field.endsWith('_id') && refs[value]) {
    return refs[value];
  }
  return show(value);
}

/** One line per changed field, in words, e.g. `Manager: — → Ada Sample`. */
export function describePartyChange(v: PartyVersion): string[] {
  let head: string;
  if (v.entity === 'team_member') {
    head = { I: 'Added to a team', U: 'Role in a team changed', D: 'Removed from a team' }[v.op];
  } else {
    head = { I: 'Created', U: 'Changed', D: 'Deleted' }[v.op];
  }
  const lines = Object.entries(v.diff)
    .filter(([field, change]) => !HIDDEN.has(field) && !(field === 'shared_read' && v.op === 'I' && !lastOf(change)))
    .map(([field, change]) => {
      const [before, after] = Array.isArray(change) ? change : [null, change];
      const label = FIELDS[field] ?? field;
      if (v.op === 'U') {
        return `${label}: ${shown(field, before, v.refs)} → ${shown(field, after, v.refs)}`;
      }
      return `${label}: ${shown(field, after ?? before, v.refs)}`;
    });
  return [head, ...lines];
}

/**
 * A failed save, in words. A 409 is either a stale version (someone else changed it) or a duplicate (`taken` says
 * what must be unique).
 */
export function partySaveError(e: unknown, what: string, taken: string): string {
  const status = e instanceof ApiError ? e.status : null;
  const detail = e instanceof ApiError ? e.message : '';
  if (status === 409 && detail === 'already exists') {
    return `${what} could not be saved: ${taken}`;
  }
  return saveErrorText(status, detail, what);
}
