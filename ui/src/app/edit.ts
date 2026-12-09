import { AttributeDefinition, CiClass } from './api';

type Json = string | number | boolean | null | Json[] | { [key: string]: Json };

/** A field's text as typed, or a reason why it cannot be saved. */
export type Parsed = { ok: true; value: Json } | { ok: false; error: string };

/** The kind of form control an attribute needs. */
export function controlFor(def: AttributeDefinition): 'select' | 'textarea' | 'date' | 'input' {
  switch (def.data_type) {
    case 'bool':
    case 'enum':
    case 'lookup':
      return 'select';
    case 'text':
    case 'markdown':
    case 'json':
      return 'textarea';
    case 'date':
      return 'date';
    default:
      return 'input';
  }
}

/**
 * Choices of a select control: the empty choice comes first and means "not set". For a value from a list, the active
 * values, plus `current` when it is a value that is no longer active (so an edit does not lose it).
 */
export function choicesFor(def: AttributeDefinition, current = ''): { value: string; label: string }[] {
  if (def.data_type === 'bool') {
    return [
      { value: 'true', label: 'Yes' },
      { value: 'false', label: 'No' },
    ];
  }
  if (def.data_type === 'lookup') {
    return (def.lookup_values ?? [])
      .filter((v) => v.active || v.code === current)
      .map((v) => ({ value: v.code, label: v.active ? v.label : `${v.label} (no longer used)` }));
  }
  return (def.enum_values ?? []).map((v) => ({ value: v, label: v }));
}

/** A short example of what to type, for types where the format is not obvious. */
export function exampleFor(def: AttributeDefinition): string {
  switch (def.data_type) {
    case 'timestamp':
      return '2026-12-31T14:30:00Z';
    case 'ip':
      return '10.0.0.12';
    case 'cidr':
      return '10.0.0.0/24';
    case 'mac':
      return '00:1a:2b:3c:4d:5e';
    case 'ci_ref':
      return 'ID of a configuration item';
    case 'url':
      return 'https://wiki.example.org/page';
    case 'email':
      return 'team@example.org';
    case 'phone':
      return '+33 1 23 45 67 89';
    case 'duration':
      return 'PT4H (4 hours), P2D (2 days)';
    default:
      return '';
  }
}

/** The type of an input field, so phones and mail programs offer the right keyboard. */
export function inputTypeFor(def: AttributeDefinition): 'url' | 'email' | 'tel' | 'text' {
  switch (def.data_type) {
    case 'url':
      return 'url';
    case 'email':
      return 'email';
    case 'phone':
      return 'tel';
    default:
      return 'text';
  }
}

// The same checks as the database (cmdb.attr_value_ok, migration 0020).

// The white space of `\s`, written out with the same characters as the database (`ws` in cmdb.attr_value_ok).
const SPACE = '\\u0009-\\u000d\\u0020\\u00a0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000\\ufeff';
const WEB_ADDRESS = new RegExp(`^https?://[^/?#@${SPACE}]+([/?#][^${SPACE}]*)?$`, 'i');
// eslint-disable-next-line no-control-regex
const CONTROL = /[\u0000-\u001f\u007f-\u009f]/;

/** A web address: http or https, a host, no space or control character, no user name before the host. */
export function isWebAddress(text: string): boolean {
  return text.length <= 2048 && !CONTROL.test(text) && WEB_ADDRESS.test(text);
}

/** The longest Markdown value, in characters (as cmdb.attr_value_ok). */
export const MARKDOWN_MAX = 20000;

/** An email address, as browsers check it. */
export function isEmail(text: string): boolean {
  return (
    text.length <= 254 &&
    /^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)*$/.test(text)
  );
}

/** A phone number in international format: +, then 7 to 15 digits; spaces, dots, dashes and brackets allowed. */
export function isPhone(text: string): boolean {
  const digits = text.replace(/[^0-9]/g, '').length;
  return /^\+[1-9][0-9 ().-]*[0-9]$/.test(text) && digits >= 7 && digits <= 15;
}

/** An ISO 8601 duration: P2D, PT4H30M, P1Y2M, P2W. */
export function isDuration(text: string): boolean {
  return /^P(\d+Y)?(\d+M)?(\d+W)?(\d+D)?(T(\d+H)?(\d+M)?(\d+([.,]\d+)?S)?)?$/.test(text) && !/^PT?$/.test(text) && !/T$/.test(text);
}

/** A stored value as the text of its form field. */
export function fieldText(def: AttributeDefinition, value: unknown): string {
  if (value === null || value === undefined) {
    return '';
  }
  if (def.data_type === 'json') {
    return JSON.stringify(value, null, 2);
  }
  if (typeof value === 'object') {
    return JSON.stringify(value);
  }
  return String(value as string | number | boolean);
}

/** The value to store for the text of a field. Empty means "not set" (`null`). */
export function parseField(def: AttributeDefinition, text: string): Parsed {
  const raw = def.data_type === 'text' || def.data_type === 'markdown' || def.data_type === 'json' ? text : text.trim();
  if (raw.trim() === '') {
    return def.is_required ? { ok: false, error: `${def.label} is required.` } : { ok: true, value: null };
  }
  switch (def.data_type) {
    case 'int':
      return /^[-+]?\d+$/.test(raw) && Number.isSafeInteger(Number(raw))
        ? { ok: true, value: Number(raw) }
        : { ok: false, error: `${def.label} must be a whole number.` };
    case 'decimal': {
      const n = Number(raw);
      return /^[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$/.test(raw) && Number.isFinite(n)
        ? { ok: true, value: n }
        : { ok: false, error: `${def.label} must be a number, for example 12.5.` };
    }
    case 'bool':
      return raw === 'true' || raw === 'false' ? { ok: true, value: raw === 'true' } : { ok: false, error: `Choose Yes or No for ${def.label}.` };
    case 'enum':
      return (def.enum_values ?? []).includes(raw) ? { ok: true, value: raw } : { ok: false, error: `Choose a value for ${def.label}.` };
    case 'lookup':
      return (def.lookup_values ?? []).some((v) => v.code === raw)
        ? { ok: true, value: raw }
        : { ok: false, error: `Choose a value of the list for ${def.label}.` };
    case 'date':
      return /^\d{4}-\d{2}-\d{2}$/.test(raw) ? { ok: true, value: raw } : { ok: false, error: `${def.label} must be a date, for example 2026-12-31.` };
    case 'url':
      return isWebAddress(raw) ? { ok: true, value: raw } : { ok: false, error: `${def.label} must be a web address that starts with http:// or https://.` };
    case 'email':
      return isEmail(raw) ? { ok: true, value: raw } : { ok: false, error: `${def.label} must be an email address, for example team@example.org.` };
    case 'phone':
      return isPhone(raw)
        ? { ok: true, value: raw }
        : { ok: false, error: `${def.label} must be a phone number in international format, for example +33 1 23 45 67 89.` };
    case 'duration':
      return isDuration(raw) ? { ok: true, value: raw } : { ok: false, error: `${def.label} must be a duration such as PT4H (4 hours) or P2D (2 days).` };
    case 'markdown':
      return raw.length <= MARKDOWN_MAX
        ? { ok: true, value: raw }
        : { ok: false, error: `${def.label} is too long: at most 20,000 characters, now ${raw.length.toLocaleString('en')}.` };
    case 'json':
      try {
        return { ok: true, value: JSON.parse(raw) as Json };
      } catch {
        return { ok: false, error: `${def.label} is not valid JSON.` };
      }
    default:
      return { ok: true, value: raw };
  }
}

/** The result of reading every attribute field of a form. */
export interface AttributeChanges {
  /** Attributes to send: for a new CI, the ones set; for an edit, only the changed ones (`null` removes one). */
  attrs: Record<string, Json>;
  /** Field errors by attribute code. Nothing is sent while there are some. */
  errors: Record<string, string>;
}

/**
 * Read the attribute fields. With `stored` (an edit), only changes are kept, as a merge patch; without it (a new
 * CI), every attribute that is set is kept.
 */
export function attributeChanges(
  defs: AttributeDefinition[],
  texts: Record<string, string>,
  stored?: Record<string, unknown>,
): AttributeChanges {
  const attrs: Record<string, Json> = {};
  const errors: Record<string, string> = {};
  for (const def of defs) {
    const parsed = parseField(def, texts[def.code] ?? '');
    if (!parsed.ok) {
      errors[def.code] = parsed.error;
      continue;
    }
    if (stored === undefined) {
      if (parsed.value !== null) {
        attrs[def.code] = parsed.value;
      }
      continue;
    }
    const before = stored[def.code] ?? null;
    if (JSON.stringify(before) !== JSON.stringify(parsed.value)) {
      attrs[def.code] = parsed.value;
    }
  }
  return { attrs, errors };
}

/** Classes a CI can be created in (not abstract, not deprecated), in tree order. */
export function concreteClasses(classes: CiClass[]): { code: string; label: string }[] {
  return classes.filter((c) => !c.is_abstract && !c.deprecated).map((c) => ({ code: c.code, label: c.label }));
}

/** A failed save, in words. `detail` is the server's own message, if any. */
export function saveErrorText(status: number | null, detail: string, what: string): string {
  if (status === null) {
    return `${what} could not be saved: the server cannot be reached.`;
  }
  // A value another item holds already (a uniqueness rule, ADR 0023): the server says which.
  if (status === 409 && detail.includes('already')) {
    return `${what} could not be saved: ${detail}.`;
  }
  if (status === 409) {
    return `${what} was changed by someone else since you opened it. Your changes are not saved. Open it again to see the new version.`;
  }
  if (status === 404) {
    return `${what} was not found. It may have been deleted.`;
  }
  if ((status === 422 || status === 403) && detail) {
    return `${what} could not be saved: ${detail}.`;
  }
  return `${what} could not be saved: the server answered with an error (${status}).`;
}
