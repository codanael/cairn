import { TicketSystem, TicketSystemList } from './api';
import { safeHref } from './markdown';

// Small rules of the ticket links (roadmap 7.4, ADR 0069), shared by the history of an item, the block "Tickets" and
// the page "Ticket tools". The server builds the address of every ticket link it gives; only the ticket of a change
// (its `ticket_ref`) is linked here, by the same rule.

/**
 * The characters a reference or the label of a ticket link never holds: the control characters and the invisible
 * format characters. The list of `collab.label_ok` (migration 0079) and `collab.ticket_ref_ok` (migration 0081), as
 * `NOT_IN_LABEL` of ci-files.ts.
 */
// eslint-disable-next-line no-control-regex
export const NOT_IN_TICKET_TEXT = /[\u0000-\u001f\u007f-\u009f\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]/;

/**
 * A reference percent-encoded as `collab.percent_encode` of migration 0081 does: every byte but the letters, the
 * digits and `-._~`. `encodeURIComponent` leaves `!'()*` too: they are encoded here, so both give the same address.
 */
export function encodeRef(ref: string): string {
  return encodeURIComponent(ref).replace(/[!'()*]/g, (c) => '%' + c.charCodeAt(0).toString(16).toUpperCase());
}

/**
 * Does the reference have the form of the references of the tool? The pattern must match the whole reference, as
 * on the server. A pattern the browser cannot read (the server reads regular expressions a little differently) gives
 * null: the server decides.
 */
export function refMatches(pattern: string | null | undefined, ref: string): boolean | null {
  if (!pattern) {
    return true;
  }
  try {
    return new RegExp(`^(?:${pattern})$`).test(ref);
  } catch {
    return null;
  }
}

/** The address of ticket `ref` of a tool, or null when it is not a safe http or https address. */
export function ticketUrl(system: Pick<TicketSystem, 'url_template'>, ref: string): string | null {
  return safeHref(system.url_template.replace('{ref}', encodeRef(ref)));
}

/**
 * The address of the ticket of a change (`change_set.ticket_ref`) in the default tool, or null: no default tool,
 * a tool turned off, or a reference that does not have the form of its references.
 */
export function changeTicketUrl(systems: TicketSystemList | null, ref: string | null | undefined): string | null {
  const value = ref?.trim();
  const tool = systems?.items.find((s) => s.code === systems.default_code);
  if (!value || !tool || !tool.active || refMatches(tool.ref_pattern, value) !== true) {
    return null;
  }
  return ticketUrl(tool, value);
}

/** Why a URL template cannot be used, in words; null when it can (the rule of `collab.ticket_template_ok`). */
export function templateProblem(template: string): string | null {
  const value = template.trim();
  if (!value) {
    return 'Give the address of a ticket.';
  }
  if (!/^https?:\/\/[^/?#@{}]+[/?#]/i.test(value) || value.toLowerCase().includes('javascript:')) {
    return 'The address must start with https:// or http://, then the host, then a path with {ref}.';
  }
  if (value.split('{ref}').length !== 2) {
    return 'The address must hold {ref} once, where the reference of a ticket goes.';
  }
  if (/[{}]/.test(value.replace('{ref}', '')) || !safeHref(value.replace('{ref}', 'x'))) {
    return 'The address must hold no other braces, no space and no invisible character.';
  }
  return null;
}
