import { FilterField, SearchQuery, WidgetIn } from './api';
import { SearchState, emptyState, fromQuery, missing, toQuery } from './search-query';

// The widgets of the dashboard editor (roadmap 6.6, ADR 0059): a widget as the form holds it, and as the server takes
// it. No Angular here, so the unit tests need no page.

export type WidgetKind = WidgetIn['kind'];
export type WidgetSource = 'saved' | 'here';

/** The kinds of widget, in words, in the order of the form. */
export const KINDS: readonly { code: WidgetKind; label: string }[] = [
  { code: 'count', label: 'A count of items' },
  { code: 'groups', label: 'Items per value of a field' },
  { code: 'list', label: 'The first items' },
  { code: 'quality', label: 'Data quality errors per rule' },
];

/** At most this many widgets on a dashboard, as the server says. */
export const MAX_WIDGETS = 12;
/** The groups and the rows of a widget: 1 to 20, as the server says. */
export const MAX_GROUPS = 20;

/** A widget as the form holds it. The fields of the other kinds stay, so a change of kind loses nothing. */
export interface WidgetDraft {
  key: number;
  title: string;
  kind: WidgetKind;
  source: WidgetSource;
  savedQuery: string;
  /** The items of the widget when defined here. Changed in place by the condition builder. */
  state: SearchState;
  groupBy: string;
  chart: 'bars' | 'line';
  top: number | null;
  rows: number | null;
  category: string;
}

let lastKey = 0;

/** A new widget: a count of every item. */
export function newDraft(): WidgetDraft {
  return {
    key: ++lastKey,
    title: '',
    kind: 'count',
    source: 'here',
    savedQuery: '',
    state: emptyState(),
    groupBy: '',
    chart: 'bars',
    top: null,
    rows: null,
    category: '',
  };
}

function text(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

function whole(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) ? value : null;
}

/** The form of a stored widget. What the form does not know is left out (the widget then needs a fix, or a save). */
export function draftOf(definition: unknown): WidgetDraft {
  const d = newDraft();
  if (definition === null || typeof definition !== 'object' || Array.isArray(definition)) {
    return d;
  }
  const w = definition as Record<string, unknown>;
  d.title = text(w['title']);
  d.kind = KINDS.some((k) => k.code === w['kind']) ? (w['kind'] as WidgetKind) : 'count';
  if (typeof w['saved_query'] === 'string') {
    d.source = 'saved';
    d.savedQuery = w['saved_query'];
  }
  const query = w['query'];
  if (query !== null && typeof query === 'object' && !Array.isArray(query)) {
    d.state = fromQuery(query as SearchQuery);
  }
  d.groupBy = text(w['group_by']);
  d.chart = w['chart'] === 'line' ? 'line' : 'bars';
  d.top = whole(w['top']);
  d.rows = whole(w['rows']);
  d.category = text(w['category']);
  return d;
}

/** The query of a widget defined here: the columns and the sort only for a list. */
export function draftQuery(d: WidgetDraft): SearchQuery {
  const query = toQuery(d.state);
  if (d.kind !== 'list') {
    delete query.columns;
    delete query.sort;
  }
  return query;
}

/** The widget as the server takes it: only the keys of its kind. */
export function widgetOf(d: WidgetDraft): WidgetIn {
  const out: WidgetIn = { title: d.title.trim(), kind: d.kind };
  if (d.kind === 'quality') {
    if (d.category) {
      out.category = d.category;
    }
    return out;
  }
  if (d.source === 'saved') {
    out.saved_query = d.savedQuery;
  } else {
    out.query = draftQuery(d);
  }
  if (d.kind === 'groups') {
    out.group_by = d.groupBy;
    if (d.top !== null) {
      out.top = d.top;
    }
    if (d.chart === 'line') {
      out.chart = 'line';
    }
  } else if (d.kind === 'list' && d.rows !== null) {
    out.rows = d.rows;
  }
  return out;
}

/** What is not complete in a widget, in words; null when it can be sent. */
export function draftProblem(d: WidgetDraft): string | null {
  if (!d.title.trim()) {
    return 'Give the widget a title.';
  }
  if (d.kind === 'quality') {
    return null;
  }
  if (d.source === 'saved' && !d.savedQuery) {
    return 'Choose a saved search.';
  }
  if (d.source === 'here' && missing(d.state).size > 0) {
    return 'Some conditions are not complete.';
  }
  if (d.kind === 'groups' && !d.groupBy) {
    return 'Choose the field of the groups.';
  }
  const number = d.kind === 'groups' ? d.top : d.kind === 'list' ? d.rows : null;
  if (number !== null && (!Number.isInteger(number) || number < 1 || number > MAX_GROUPS)) {
    return `Give a whole number from 1 to ${MAX_GROUPS}.`;
  }
  return null;
}

/** The fields that make groups: the class, the organization, a list value, the criticality, yes or no, a model, a date. */
export function groupFields(fields: FilterField[]): FilterField[] {
  return fields.filter(
    (f) => ['class', 'org', 'list', 'criticality', 'bool', 'date', 'timestamp'].includes(f.kind) || (f.kind === 'ref' && f.data_type === null),
  );
}

/** Is the field a date (grouped by month, and so may be a line)? */
export function isDateField(fields: FilterField[], name: string): boolean {
  const f = fields.find((x) => x.field === name);
  return f !== undefined && (f.kind === 'date' || f.kind === 'timestamp');
}

/** The kind of a widget, in words. */
export function kindText(kind: string): string {
  return KINDS.find((k) => k.code === kind)?.label ?? kind;
}

/**
 * The words of a refused save: the message of the server, with "widgets[2]" as "Widget 3", as a sentence. Null when
 * the error has no message.
 */
export function widgetMessage(message: string): string {
  const text = message.replace(/widgets\[(\d+)\]/g, (_, n: string) => `widget ${Number(n) + 1}`).replace(/^the dashboard is not valid: /, '');
  return `${text.charAt(0).toUpperCase()}${text.slice(1)}.`;
}
