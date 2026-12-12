import { eolStatusText, modelText, words } from './format';

// The header and the cells of a search result, as text: shared by the saved searches and the dashboards, in a small
// file of their own so that a page that uses them does not load another page (docs/ui-design.md).

const LABELS: Record<string, string> = {
  name: 'Name',
  class: 'Class',
  lifecycle: 'Lifecycle',
  organization: 'Organization',
  criticality: 'Criticality',
  product_model: 'Product model',
  os_model: 'Operating system',
  end_of_support: 'End of support',
  eol_status: 'End of support status',
  created_at: 'Created',
  updated_at: 'Updated',
  last_seen_at: 'Last seen',
};

/** The header of a column of a result. */
export function columnLabel(column: string): string {
  const known = LABELS[column];
  if (known) {
    return known;
  }
  const parts = column.split(':');
  return words(parts.length > 1 ? parts.slice(1).join(' ') : column);
}

/** A cell of a result, as text. */
export function cellText(column: string, value: unknown): string {
  if (value === null || value === undefined) {
    return '';
  }
  if (column === 'eol_status' && typeof value === 'string') {
    return eolStatusText(value);
  }
  if (Array.isArray(value)) {
    return value.map((v) => cellText('', v)).join(', ');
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
