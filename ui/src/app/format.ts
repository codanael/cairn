import { AttributeDefinition, CiClass, CiRelationship, ContactVersion, Version } from './api';
import { safeHref } from './markdown';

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

/** One attribute of an item page: its label, its text, and how to show it. */
export interface AttributeRow {
  key: string;
  label: string;
  value: string;
  /** `link` for a web address or an email address (`href` set), `markdown` for Markdown text, else `text`. */
  kind: 'text' | 'link' | 'markdown';
  href: string | null;
}

/**
 * The attributes of an item, with the labels and types of `defs` (the class's attributes) when known: a web address and
 * an email address become links, Markdown text is shown as Markdown. Without a definition, the code and the text.
 */
export function attributeRows(attrs: Record<string, unknown>, defs: AttributeDefinition[]): AttributeRow[] {
  const byCode = new Map(defs.map((d) => [d.code, d]));
  return attributeList(attrs).map(({ key, value }) => {
    const def = byCode.get(key);
    const raw = attrs[key];
    const row: AttributeRow = { key, label: def?.label ?? key, value, kind: 'text', href: null };
    if (typeof raw !== 'string' || !def) {
      return row;
    }
    if (def.data_type === 'lookup') {
      // A value from a list: its label (the code when the list no longer has it).
      return { ...row, value: def.lookup_values?.find((v) => v.code === raw)?.label ?? raw };
    }
    if (def.data_type === 'url') {
      const href = safeHref(raw);
      return href && /^https?:/i.test(href) ? { ...row, kind: 'link', href } : row;
    }
    if (def.data_type === 'email') {
      const href = safeHref(`mailto:${raw}`);
      return href ? { ...row, kind: 'link', href } : row;
    }
    return def.data_type === 'markdown' ? { ...row, kind: 'markdown' } : row;
  });
}

/**
 * The attributes of a relationship on one line (ADR 0025), with the labels and the list values of its type when known,
 * e.g. `Protocol: HTTPS · Port: 443`. Empty when it has none.
 */
export function relAttributeText(attrs: Record<string, unknown> | undefined, defs: AttributeDefinition[]): string {
  return attributeRows(attrs ?? {}, defs)
    .map((r) => `${r.label}: ${r.value}`)
    .join(' · ');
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

/** Fields of an item stored as ids, with the words of the history. */
const ID_FIELDS: Record<string, string> = { org_id: 'organization', product_model_id: 'product model', os_model_id: 'operating system' };

const IDENTIFIER_OPERATIONS: Record<string, string> = { I: 'Identifier added', U: 'Identifier changed', D: 'Identifier removed' };

/** A version of an identifier (ADR 0024) in words, e.g. `Identifier added`, `Serial number: CZ-123`, `source: vcenter`. */
function describeIdentifierChange(version: Version): string[] {
  const diff = version.diff;
  const pick = (field: string, side: 0 | 1) => {
    const change = diff[field];
    return Array.isArray(change) ? change[side] : undefined;
  };
  const kind = String(pick('kind', 1) ?? pick('kind', 0) ?? Object.keys(version.refs ?? {})[0] ?? '');
  const label = version.refs?.[kind] ?? words(kind);
  const lines = [IDENTIFIER_OPERATIONS[version.op] ?? version.op];
  if ('value' in diff) {
    lines.push(version.op === 'U' ? `${label}: ${show(pick('value', 0))} → ${show(pick('value', 1))}` : `${label}: ${show(pick('value', version.op === 'D' ? 0 : 1))}`);
  } else {
    lines.push(label);
  }
  if ('source' in diff && (pick('source', 0) ?? pick('source', 1)) !== null) {
    lines.push(version.op === 'U' ? `source: ${show(pick('source', 0))} → ${show(pick('source', 1))}` : `source: ${show(pick('source', version.op === 'D' ? 0 : 1))}`);
  }
  return lines;
}

/** One line per changed field, e.g. `lifecycle: "planned" → "active"`. */
export function describeChange(version: Version): string[] {
  if (version.kind === 'identifier') {
    return describeIdentifierChange(version);
  }
  const what = version.kind === 'relationship' ? `Relationship ${words(version.rel_type ?? '').toLowerCase()}` : 'CI';
  // A deleted item or relationship brought back (ADR 0027): its deletion time goes back to empty.
  const gone = version.diff['deleted_at'];
  const restored = version.op === 'U' && Array.isArray(gone) && gone[0] !== null && gone[1] === null;
  const head = `${restored ? 'Restored' : (OPERATIONS[version.op] ?? version.op)}: ${what}`;
  const refs = version.refs ?? {};
  const lines = Object.entries(version.diff).map(([field, change]) => {
    const [before, after] = Array.isArray(change) ? change : [null, change];
    // The owner and the models are stored as ids: show their names, as the history gives them.
    const label = ID_FIELDS[field] ?? field;
    const text = (value: unknown) => (field in ID_FIELDS && typeof value === 'string' && refs[value] ? refs[value] : show(value));
    return version.op === 'U' ? `${label}: ${text(before)} → ${text(after)}` : `${label}: ${text(after ?? before)}`;
  });
  return [head, ...lines];
}

const CONTACT_OPERATIONS: Record<string, string> = { I: 'Contact added', U: 'Contact changed', D: 'Contact removed' };

/** A version of a contact in words, e.g. `Contact added`, `role: owner`, `person or team: Pat Sample`. */
export function describeContactChange(version: ContactVersion): string[] {
  const head = CONTACT_OPERATIONS[version.op] ?? version.op;
  const lines: string[] = [];
  for (const [field, change] of Object.entries(version.diff)) {
    const [before, after] = Array.isArray(change) ? change : [null, change];
    if (field === 'party_id') {
      const name = (value: unknown) => (typeof value === 'string' ? (version.refs[value] ?? 'unknown') : show(value));
      lines.push(`person or team: ${name(after ?? before)}`);
    } else if (field === 'role') {
      lines.push(version.op === 'U' ? `role: ${show(before)} → ${show(after)}` : `role: ${show(after ?? before)}`);
    }
  }
  // A change or a removal does not repeat who: the history names them in `refs`.
  const names = Object.values(version.refs);
  if (!('party_id' in version.diff) && names.length === 1) {
    lines.unshift(`person or team: ${names[0]}`);
  }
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

/** The levels of business criticality, from the highest (ADR 0018). */
export const CRITICALITIES = ['critical', 'high', 'medium', 'low'] as const;
export type Criticality = (typeof CRITICALITIES)[number];

/** `high` → `High`; no criticality → `Not set`. Plain text: criticality is a normal state, never a badge. */
export function criticalityText(level: string | null | undefined): string {
  return level ? words(level) : 'Not set';
}

/** A value of the `criticality` query parameter, or null when it is not a known level. */
export function criticalityOf(value: string | null | undefined): Criticality | null {
  return CRITICALITIES.find((c) => c === value) ?? null;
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

/** The states of an end of support, the most urgent first (ADR 0021). */
export const EOL_STATUSES = ['ended', 'ending_soon', 'supported', 'unknown'] as const;
export type EolStatus = (typeof EOL_STATUSES)[number];

const EOL_WORDS: Record<EolStatus, string> = { ended: 'Ended', ending_soon: 'Ends soon', supported: 'Supported', unknown: 'Not known' };

/** `ending_soon` → `Ends soon`. Plain text: only an ended support is shown in colour (docs/ui-design.md). */
export function eolStatusText(status: string | null | undefined): string {
  return EOL_WORDS[eolStatusOf(status) ?? 'unknown'];
}

/** The status and its date, e.g. `Ends soon (2027-03-31)`; `Not known` without a date. */
export function eolText(status: string | null | undefined, end: string | null | undefined): string {
  const words = eolStatusText(status);
  return end ? `${words} (${end})` : words;
}

/** A value of the `eol_status` query parameter, or null when it is not a known status. */
export function eolStatusOf(value: string | null | undefined): EolStatus | null {
  return EOL_STATUSES.find((s) => s === value) ?? null;
}

/** The kinds of product model, with their words. */
export const MODEL_KINDS = [
  { code: 'hardware', label: 'Hardware' },
  { code: 'os', label: 'Operating system' },
  { code: 'software', label: 'Software' },
  { code: 'appliance', label: 'Appliance' },
] as const;
export type ModelKind = (typeof MODEL_KINDS)[number]['code'];

/** `os` → `Operating system`. */
export function modelKindText(kind: string): string {
  return MODEL_KINDS.find((k) => k.code === kind)?.label ?? words(kind);
}

/** A product model in one line: `Dell PowerEdge R740`, with its version when it has one. */
export function modelText(model: { manufacturer: string | { name: string }; name: string; version: string }): string {
  const maker = typeof model.manufacturer === 'string' ? model.manufacturer : model.manufacturer.name;
  return [maker, model.name, model.version].filter((part) => part).join(' ');
}

/** The words for a match of a vulnerability that is less exact: by CPE name (NVD), or in the scheme generic. */
export const LESS_EXACT = 'less exact: matched by CPE name';
