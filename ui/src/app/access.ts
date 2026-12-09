import { AccessChange, Grant, Grantee } from './api';

// Small helpers of the access page, apart from it: the person page uses `overseers`, and importing access-page.ts
// would bring the whole page into that page's download.

export type Level = Grant['level'];

export const LEVELS: readonly { code: Level; label: string }[] = [
  { code: 'read', label: 'Read' },
  { code: 'write', label: 'Write' },
  { code: 'overseer', label: 'Overseer' },
];

export function levelLabel(level: Level | null | undefined): string {
  return LEVELS.find((l) => l.code === level)?.label ?? '—';
}

/** The kind of a grantee, in words. */
export function granteeKind(grantee: Grantee): string {
  return { person: 'Person', team: 'Team', machine: 'Machine client' }[grantee.kind];
}

/** One overseer: a person, team or machine client, and the organizations they oversee, by name. */
export interface Overseer {
  grantee: Grantee;
  organizations: string[];
}

/** The grantees with at least one `overseer` grant, by name, each with the organizations they oversee, by name. */
export function overseers(grants: readonly Grant[]): Overseer[] {
  const byGrantee = new Map<string, Overseer>();
  for (const g of grants) {
    if (g.level !== 'overseer') {
      continue;
    }
    const key = g.grantee.id ?? `machine:${g.grantee.name}`;
    const entry = byGrantee.get(key) ?? { grantee: g.grantee, organizations: [] };
    entry.organizations.push(g.organization.name);
    byGrantee.set(key, entry);
  }
  const sorted = Array.from(byGrantee.values());
  for (const o of sorted) {
    o.organizations.sort((a, b) => a.localeCompare(b));
  }
  return sorted.sort((a, b) => a.grantee.name.localeCompare(b.grantee.name));
}

/** A change of the history, in words: "Write → Overseer", "Check turned on". */
export function accessChangeText(change: AccessChange): string {
  if (change.kind === 'switch') {
    return change.checked ? 'Check turned on' : 'Check turned off';
  }
  if (change.kind === 'read_switch') {
    return change.checked ? 'Reading by organization turned on' : 'Reading by organization turned off';
  }
  if (change.old_level === null) {
    return `Given: ${levelLabel(change.new_level)}`;
  }
  if (change.new_level === null) {
    return `Removed: ${levelLabel(change.old_level)}`;
  }
  return `${levelLabel(change.old_level)} → ${levelLabel(change.new_level)}`;
}
