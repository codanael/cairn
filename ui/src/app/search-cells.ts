import { FilterField } from './api';
import { eolStatusText, modelText, words } from './format';

// The columns and cells of a result of the filter engine (ADR 0052), as text: the search page and the item list with
// chosen columns (UX plan step U10) show them the same way.

/** The label of a column: the label of its field, or its code in words when the field is not known. */
export function columnLabel(code: string, fields: readonly FilterField[]): string {
  const known = fields.find((f) => f.field === code);
  if (known) {
    return known.label;
  }
  const [head, rest] = code.split(':');
  return words(rest ?? head);
}

/** A cell as text: names for codes, the name of an organization or a model, lists joined; empty for no value. */
export function cellText(column: string, value: unknown, fields: readonly FilterField[], classLabel: (code: string) => string): string {
  if (value === null || value === undefined) {
    return '';
  }
  if (column === 'class' && typeof value === 'string') {
    return classLabel(value);
  }
  if (column === 'eol_status' && typeof value === 'string') {
    return eolStatusText(value);
  }
  const choice = fields.find((f) => f.field === column)?.values?.find((v) => v.code === value);
  if (choice) {
    return choice.label;
  }
  if (Array.isArray(value)) {
    return value.map((v) => cellText('', v, fields, classLabel)).join(', ');
  }
  if (typeof value === 'boolean') {
    return value ? 'Yes' : 'No';
  }
  if (typeof value === 'object') {
    const o = value as Record<string, unknown>;
    if (typeof o['manufacturer'] === 'string' && typeof o['name'] === 'string' && typeof o['version'] === 'string') {
      return modelText({ manufacturer: o['manufacturer'], name: o['name'], version: o['version'] });
    }
    return typeof o['name'] === 'string' ? o['name'] : JSON.stringify(value);
  }
  return String(value);
}
