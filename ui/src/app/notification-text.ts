import { Notification } from './api';

/**
 * The sentences of the notifications in Cairn (ADR 0073), built here from the names and codes of a line (`params`), so
 * that a French build can say them in French later. Used by the panel of the bell and the page "Notifications", which
 * load on first use: this file is not in the first download.
 */

/** What happened, for one item and for many, by type of event; the first type of this list wins. */
const WHAT: [string, string, string][] = [
  ['ci.deleted', 'was deleted', 'were deleted'],
  ['ci.moved_out', 'was moved to another organization', 'were moved to another organization'],
  ['ci.moved', 'was moved here', 'were moved here'],
  ['ci.lifecycle_changed', 'changed its lifecycle', 'changed their lifecycle'],
  ['ci.restored', 'was restored', 'were restored'],
  ['ci.created', 'was created', 'were created'],
  ['ci.updated', 'was changed', 'were changed'],
  ['rel.created', 'got a new relationship', 'got new relationships'],
  ['rel.deleted', 'lost a relationship', 'lost relationships'],
  ['note.added', 'got a note', 'got notes'],
  ['attachment.added', 'got a file', 'got files'],
  ['link.added', 'got a web link', 'got web links'],
  ['ticket.linked', 'was linked to a ticket', 'were linked to tickets'],
];

/** An object of the params (the item, the lifecycle), or null. */
function part(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : null;
}

function text(value: unknown): string | null {
  return typeof value === 'string' && value ? value : null;
}

/** A lifecycle code in words: `end_of_life` gives "end of life". */
function state(value: unknown): string | null {
  const code = text(value);
  return code ? code.replace(/_/g, ' ') : null;
}

/** The name of the item of a line about one item; null for a line about many. */
export function itemName(n: Notification): string | null {
  return text(part(n.params['item'])?.['name']);
}

/**
 * What happened, without the name of the item: "was deleted by ana", "is now retired by ana", "was moved to Alpha
 * Retail by ana" (the line of the new organization; the line of the old one says "was moved to another
 * organization"). For a line about many
 * items the sentence starts with their count: "500 items are now retired by ana".
 */
export function notificationText(n: Notification): string {
  const types = Array.isArray(n.params['types']) ? n.params['types'].filter((t): t is string => typeof t === 'string') : [];
  const many = n.item_count > 1;
  const to = state(part(n.params['lifecycle'])?.['to']);
  const first = WHAT.find(([type]) => types.includes(type));
  let what: string;
  // A line of ci.moved belongs to the new organization of the item: name it when it still exists.
  const org = text(n.organization?.name);
  if (first?.[0] === 'ci.lifecycle_changed' && to) {
    what = `${many ? 'are' : 'is'} now ${to}`;
  } else if (first?.[0] === 'ci.moved' && org) {
    what = `${many ? 'were' : 'was'} moved to ${org}`;
  } else if (first) {
    what = many ? first[2] : first[1];
  } else {
    what = many ? 'were changed' : 'was changed';
  }
  const actor = text(n.params['actor']);
  const by = actor ? ` by ${actor}` : '';
  return many ? `${n.item_count.toLocaleString('en')} items ${what}${by}` : `${what}${by}`;
}

/** The name of the trigger that made the line, for its second line. */
export function notificationSource(n: Notification): string {
  return text(n.params['trigger_name']) ?? text(n.params['trigger']) ?? 'Cairn';
}
