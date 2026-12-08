import { CiClass, CiRelationship, Version } from './api';

/** `virtual_machine` → `Virtual machine`. */
export function words(code: string): string {
  const text = code.replaceAll('_', ' ');
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** A stored value as plain text for a key/value list. */
export function show(value: unknown): string {
  if (value === null || value === undefined) {
    return '—';
  }
  if (typeof value === 'string') {
    return value;
  }
  return typeof value === 'object' ? JSON.stringify(value) : String(value);
}

export function attributeList(attrs: Record<string, unknown>): { key: string; value: string }[] {
  return Object.keys(attrs)
    .sort()
    .map((key) => ({ key, value: show(attrs[key]) }));
}

export interface RelationshipGroup {
  label: string;
  direction: 'outgoing' | 'incoming';
  items: CiRelationship[];
}

/** Group relationships by what they say, e.g. "runs on" or "is used by", keeping the API order. */
export function groupRelationships(rels: CiRelationship[]): RelationshipGroup[] {
  const groups = new Map<string, RelationshipGroup>();
  for (const rel of rels) {
    const key = `${rel.direction}:${rel.label}`;
    const group = groups.get(key) ?? { label: rel.label, direction: rel.direction, items: [] };
    group.items.push(rel);
    groups.set(key, group);
  }
  return [...groups.values()];
}

const OPERATIONS: Record<string, string> = { I: 'Created', U: 'Changed', D: 'Deleted' };

/** One line per changed field, e.g. `lifecycle: "planned" → "active"`. */
export function describeChange(version: Version): string[] {
  const what = version.kind === 'relationship' ? `Relationship ${words(version.rel_type ?? '').toLowerCase()}` : 'CI';
  const head = `${OPERATIONS[version.op] ?? version.op}: ${what}`;
  const refs = version.refs ?? {};
  const lines = Object.entries(version.diff).map(([field, change]) => {
    const [before, after] = Array.isArray(change) ? change : [null, change];
    // The owner is stored as an id: show the organization's name, as the history gives it.
    const label = field === 'org_id' ? 'organization' : field;
    const text = (value: unknown) => (field === 'org_id' && typeof value === 'string' && refs[value] ? refs[value] : show(value));
    return version.op === 'U' ? `${label}: ${text(before)} → ${text(after)}` : `${label}: ${text(after ?? before)}`;
  });
  return [head, ...lines];
}

/** Classes in tree order with their depth, for an indented drop-down. The root is left out: it means "all". */
export function classOptions(classes: CiClass[]): { code: string; label: string; depth: number }[] {
  const depth = new Map<string, number>();
  const options: { code: string; label: string; depth: number }[] = [];
  for (const c of classes) {
    const d = c.parent === null ? 0 : (depth.get(c.parent) ?? 0) + 1;
    depth.set(c.code, d);
    if (c.parent !== null) {
      options.push({ code: c.code, label: c.label, depth: d - 1 });
    }
  }
  return options;
}

export function errorText(status: number | null, what: string): string {
  if (status === 404) {
    return `${what} was not found.`;
  }
  if (status === null) {
    return `${what} could not be loaded: the server cannot be reached.`;
  }
  return `${what} could not be loaded: the server answered with an error (${status}).`;
}
