/** Times of the CMDB at a past date (ADR 0057): between the `at` of the API and the `datetime-local` fields. */

/** The value of a `datetime-local` field (local time, to the second) for a time; empty for an unreadable one. */
export function localInput(iso: string): string {
  const t = atDate(iso);
  if (t === null) {
    return '';
  }
  const two = (n: number) => String(n).padStart(2, '0');
  return `${t.getFullYear()}-${two(t.getMonth() + 1)}-${two(t.getDate())}T${two(t.getHours())}:${two(t.getMinutes())}:${two(t.getSeconds())}`;
}

/** The `at` of the address for the value of a `datetime-local` field (local time): ISO 8601 in UTC; null for now. */
export function atOfInput(value: string): string | null {
  if (!value) {
    return null;
  }
  const t = new Date(value);
  return Number.isNaN(t.getTime()) ? null : t.toISOString();
}

/**
 * The time of an `at` as the API reads it: a date alone is the end of that day in UTC, a time without an offset is
 * UTC. Null for an unreadable one.
 */
export function atDate(at: string): Date | null {
  let text = at.trim();
  if (/^\d{4}-\d{2}-\d{2}$/.test(text)) {
    text += 'T23:59:59.999Z';
  } else {
    text = text.replace(' ', 'T').replace(/([+-]\d{2})(\d{2})$/, '$1:$2').replace(/([+-]\d{2})$/, '$1:00');
    if (/T[\d:.]+$/.test(text)) {
      text += 'Z';
    }
  }
  const t = new Date(text);
  return Number.isNaN(t.getTime()) ? null : t;
}
