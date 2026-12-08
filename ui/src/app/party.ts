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

/** One organization of the tree view, with what the view needs. */
export interface TreeRow {
  node: OrganizationNode;
  /** 1 for a root (aria-level). */
  level: number;
  hasChildren: boolean;
  expanded: boolean;
  /** Position among its siblings, from 1, and their number (aria-posinset, aria-setsize). */
  position: number;
  siblings: number;
}

/**
 * The rows to show: the API gives the tree depth first, so a node is visible when every ancestor is expanded.
 * `expanded` holds the ids of the expanded organizations.
 */
export function visibleRows(nodes: OrganizationNode[], expanded: ReadonlySet<string>): TreeRow[] {
  const siblings = new Map<string | null, number>();
  for (const n of nodes) {
    siblings.set(n.parent_id, (siblings.get(n.parent_id) ?? 0) + 1);
  }
  const seen = new Map<string | null, number>();
  const shown = new Set<string>();
  const rows: TreeRow[] = [];
  for (const n of nodes) {
    const position = (seen.get(n.parent_id) ?? 0) + 1;
    seen.set(n.parent_id, position);
    const visible = n.parent_id === null || (shown.has(n.parent_id) && expanded.has(n.parent_id));
    if (!visible) {
      continue;
    }
    shown.add(n.id);
    rows.push({
      node: n,
      level: n.depth + 1,
      hasChildren: n.children > 0,
      expanded: n.children > 0 && expanded.has(n.id),
      position,
      siblings: siblings.get(n.parent_id) ?? 1,
    });
  }
  return rows;
}

/** The organizations to expand at first: the roots, so the first two levels are visible. */
export function initiallyExpanded(nodes: OrganizationNode[]): Set<string> {
  return new Set(nodes.filter((n) => n.parent_id === null && n.children > 0).map((n) => n.id));
}

/** An organization as a choice of a drop-down: its id and its name, indented by its depth. */
export interface OrganizationChoice {
  id: string;
  label: string;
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
export function organizationOptions(nodes: OrganizationNode[]): { id: string; label: string }[] {
  return nodes.map((n) => ({ id: n.id, label: `${' '.repeat(n.depth)}${n.name}${n.active ? '' : ' (inactive)'}` }));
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
