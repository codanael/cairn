import { Notification } from './api';

/**
 * The sentences of the notifications in Cairn (ADR 0073), built here from the names and codes of a line (`params`), so
 * that a French build can say them in French later. A mention (ADR 0075) says who mentioned the person, with a link to
 * the note. Used by the panel of the bell and the page "Notifications", which load on first use: this file is not in
 * the first download.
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
  ['date.approaching', 'reaches a date to watch', 'reach a date to watch'],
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
  if (n.kind === 'date_alert') {
    return dateAlertText(n);
  }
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
  // The actor of a date.approaching event is the job: no "by notify.date_alerts".
  const by = actor && !types.includes('date.approaching') ? ` by ${actor}` : '';
  return many ? `${n.item_count.toLocaleString('en')} items ${what}${by}` : `${what}${by}`;
}

/**
 * The sentence of an alert before a date (ADR 0076), without the name of the item: "reaches its end of support on
 * 2027-01-11, in 25 days"; for many items "12 items reach their end of support within 30 days".
 */
function dateAlertText(n: Notification): string {
  const label = text(n.params['field_label']);
  const field = label ? label.charAt(0).toLowerCase() + label.slice(1) : 'date';
  if (n.item_count > 1) {
    const days = Array.isArray(n.params['days']) ? n.params['days'].filter((d): d is number => typeof d === 'number') : [];
    const count = `${n.item_count.toLocaleString('en')} items reach their ${field}`;
    const most = days.length ? Math.max(...days) : null;
    return most === 0 ? `${count} today` : most === 1 ? `${count} within 1 day` : `${count} within ${most ?? '?'} days`;
  }
  const left = n.params['days_left'];
  const when = typeof left !== 'number' ? 'in ? days' : left === 0 ? 'today' : left === 1 ? 'in 1 day' : `in ${left} days`;
  return `reaches its ${field} on ${text(n.params['date']) ?? '?'}, ${when}`;
}

/** The name of the trigger that made the line, for its second line; "A mention" for a mention. */
export function notificationSource(n: Notification): string {
  if (n.kind === 'mention') {
    return 'A mention';
  }
  if (n.kind === 'date_alert') {
    return text(n.params['alert_name']) ?? text(n.params['alert']) ?? 'Cairn';
  }
  return text(n.params['trigger_name']) ?? text(n.params['trigger']) ?? 'Cairn';
}

/**
 * The sentence of a mention (ADR 0075), before the link to the note: "ana mentioned you in a note on" (then the name
 * of the item, as a link to the note).
 */
export function mentionText(n: Notification): string {
  return `${text(n.params['actor']) ?? 'Someone'} mentioned you in a note on`;
}

/** The fragment of the address of the note of a mention (`note-<id>`, on the tab Activity of the item); else null. */
export function noteFragment(n: Notification): string | null {
  const id = n.kind === 'mention' ? text(n.params['note_id']) : null;
  return id && /^[0-9a-fA-F-]{36}$/.test(id) ? `note-${id}` : null;
}
