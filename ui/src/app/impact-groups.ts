// The impact of an item as a list by class (UX plan step U13, section 5.4): the groups of the list, the sentence with
// the numbers, and the owners as a CSV file for the mail before a maintenance. Pure functions, used by the impact
// section (`ci-impact.ts`) and by the sentence of the Overview (`ci-impact-line.ts`), both loaded on first use.

import { criticalityText } from './format';

/** An owner of an item: a person or a team with the role `owner`. */
export interface WalkOwner {
  id: string;
  kind: 'person' | 'team';
  name: string;
}

/** One row of the list: an impacted item, or an item this one depends on. */
export interface WalkRow {
  id: string;
  name: string;
  class: string;
  depth: number;
  path: (string | null)[];
  severity?: 'down' | 'degraded';
  criticality?: string | null;
  owners?: WalkOwner[];
}

/** The rows of one class, with the words of the class. */
export interface WalkGroup {
  code: string;
  label: string;
  service: boolean;
  rows: WalkRow[];
}

/** The class of the business services: its items, and those of its subclasses, come first. */
export const SERVICE_CLASS = 'business_service';

/**
 * The rows by class: the business services first (the class and its subclasses, as `isService` says), then the
 * class with the nearest item first, then by label. The rows keep their order inside a group.
 */
export function groupRows(rows: WalkRow[], label: (code: string) => string, isService: (code: string) => boolean): WalkGroup[] {
  const groups = new Map<string, WalkGroup>();
  for (const r of rows) {
    let g = groups.get(r.class);
    if (!g) {
      g = { code: r.class, label: label(r.class), service: isService(r.class), rows: [] };
      groups.set(r.class, g);
    }
    g.rows.push(r);
  }
  const nearest = (g: WalkGroup) => Math.min(...g.rows.map((r) => r.depth));
  return [...groups.values()].sort(
    (a, b) => Number(b.service) - Number(a.service) || nearest(a) - nearest(b) || a.label.localeCompare(b.label) || a.code.localeCompare(b.code),
  );
}

/** "1 business service", "2 business services"; "1 item", "5 items". */
function count(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** "1 hidden item of another organization", "3 hidden items of other organizations". */
export function hiddenText(count: number): string {
  return count === 1 ? '1 hidden item of another organization' : `${count} hidden items of other organizations`;
}

/**
 * The numbers of the list in words: "2 business services, 5 items in all" (the business services are among the
 * items), and the hidden items of other organizations, which are counted but never named. Only hidden items: "no item
 * you may see, and 2 hidden items of other organizations". No item: null.
 */
export function countsText(rows: WalkRow[], hidden: number, isService: (code: string) => boolean): string | null {
  return countsLine(rows.length, rows.filter((r) => isService(r.class)).length, hidden);
}

/** The same words from the numbers: the items in all, the business services among them, the hidden items. */
export function countsLine(total: number, services: number, hidden: number): string | null {
  if (total === 0) {
    return hidden === 0 ? null : `no item you may see, and ${hiddenText(hidden)}`;
  }
  const parts = [services === 0 ? 'no business service' : count(services, 'business service', 'business services'), `${count(total, 'item', 'items')} in all`];
  if (hidden > 0) {
    parts.push(`and ${hiddenText(hidden)}`);
  }
  return parts.join(', ');
}

/** The sentence of the Overview: "If this item stops: 2 business services, 5 items in all." */
export function impactSentence(rows: WalkRow[], hidden: number, isService: (code: string) => boolean): string {
  return sentenceOf(countsText(rows, hidden, isService));
}

/** The sentence from the counts by class that `summary` gives (no list of items). */
export function impactSentenceOfCounts(counts: Record<string, number>, hidden: number, isService: (code: string) => boolean): string {
  const entries = Object.entries(counts);
  const total = entries.reduce((n, [, k]) => n + k, 0);
  const services = entries.filter(([code]) => isService(code)).reduce((n, [, k]) => n + k, 0);
  return sentenceOf(countsLine(total, services, hidden));
}

function sentenceOf(counts: string | null): string {
  return counts ? `If this item stops: ${counts}.` : 'If this item stops: no other item is impacted.';
}

/** The owners of a row in words: "Alma Alpha, Alpha Team", or a dash. */
export function ownersText(row: WalkRow): string {
  const names = (row.owners ?? []).map((o) => o.name);
  return names.length ? names.join(', ') : '—';
}

/**
 * A cell of the CSV file, as the export of the server writes it (`protect` in src/cairn/cmdb/export.py): a value a
 * spreadsheet would run as a formula (it starts with `=`, `+`, `-`, `@`, a tab or a carriage return) gets a leading
 * `'`, but a number written that way (`-1`, `+33 1 23 45 67 89`: only digits, spaces, `.` and `,`) cannot call
 * anything and stays as it is. Quoted when needed.
 */
export function csvCell(value: string): string {
  const safe = /^[=+\-@\t\r]/.test(value) && !/^[+-]?[0-9][0-9 .,]*$/.test(value) ? `'${value}` : value;
  return /[",\r\n]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
}

/** The byte order mark at the start of the file, as the export of the server writes it: Excel then reads UTF-8. */
export const CSV_BOM = '\ufeff';

/**
 * The owners of the items of the list as a CSV file, after the byte order mark (`CSV_BOM`): one line for each owner
 * of each item, by owner, then by depth and item. An item with no owner has one line with an empty owner, so the file
 * says who is missing. Only the rows of the list: a hidden item of another organization has no line.
 */
export function ownersCsv(rows: WalkRow[], label: (code: string) => string): string {
  const lines: { owner: string; kind: string; row: WalkRow }[] = [];
  for (const r of rows) {
    const owners = r.owners ?? [];
    if (owners.length === 0) {
      lines.push({ owner: '', kind: '', row: r });
    }
    for (const o of owners) {
      lines.push({ owner: o.name, kind: o.kind === 'team' ? 'Team' : 'Person', row: r });
    }
  }
  lines.sort(
    (a, b) =>
      Number(a.owner === '') - Number(b.owner === '') ||
      a.owner.localeCompare(b.owner) ||
      a.row.depth - b.row.depth ||
      a.row.name.localeCompare(b.row.name) ||
      a.row.id.localeCompare(b.row.id),
  );
  const head = ['Owner', 'Owner kind', 'Item', 'Class', 'Criticality', 'Depth'];
  const body = lines.map((l) => [l.owner, l.kind, l.row.name, label(l.row.class), criticalityText(l.row.criticality), String(l.row.depth)]);
  return CSV_BOM + [head, ...body].map((cells) => cells.map(csvCell).join(',')).join('\r\n') + '\r\n';
}

/** A file name from the name of the item: `owners-impact-pay-db.csv`. */
export function ownersFileName(itemName: string, view: 'impact' | 'dependencies'): string {
  const name = itemName.toLowerCase().replace(/[^a-z0-9._-]+/g, '-').replace(/^-+|-+$/g, '') || 'item';
  return `owners-${view === 'impact' ? 'impact' : 'needs'}-${name}.csv`;
}
