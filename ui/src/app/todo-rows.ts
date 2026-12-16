import { HomeTodo } from './api';

// The rows of "To do" (UX plan step U15, sections 5.1 and 5.6): one per kind of work that waits for a person in the
// data, with its count from `GET /home/todo` and the page of today that lists the same things (filtered when the page
// has the filter). Nothing is decided on "To do" itself. No Angular here, so the unit tests need no page.

/** The filter "Needs action" of Sync runs, in the address: `/sync-runs?state=needs_action`. */
export const NEEDS_ACTION = 'needs_action';

export type TodoKind = 'runs' | 'review' | 'link' | 'duplicates' | 'quality';

export interface TodoRow {
  readonly kind: TodoKind;
  /** The name of the row, also the words of its link. */
  readonly label: string;
  readonly count: number;
  /** The count as the page shows it: "1,000+" above the bound of `GET /home/todo`, else the number. */
  readonly text: string;
  /** The page that lists the same things, and its filter. */
  readonly route: string;
  readonly query: Readonly<Record<string, string>>;
  /** One line with more about it; empty when there is nothing to add. */
  readonly detail: string;
}

function n(value: number): string {
  return value.toLocaleString('en');
}

/** "2 waiting for approval, 1 held by the safety stop, 1 failed"; empty when no run needs a person. */
export function runsText(runs: HomeTodo['runs']): string {
  const out: string[] = [];
  if (runs.waiting > 0) out.push(`${n(runs.waiting)} waiting for approval`);
  if (runs.held > 0) out.push(`${n(runs.held)} held by the safety stop`);
  if (runs.failed > 0) out.push(`${n(runs.failed)} failed`);
  return out.join(', ');
}

/** "In 6 rules. The most: Application without owner (48)"; empty without an error. */
export function qualityText(quality: HomeTodo['quality']): string {
  if (!quality.day) return 'No data quality check has run yet.';
  if (quality.errors === 0) return '';
  const rules = quality.rules === 1 ? 'In 1 rule.' : `In ${n(quality.rules)} rules.`;
  return quality.worst ? `${rules} The most: ${quality.worst.name} (${n(quality.worst.errors)}).` : rules;
}

/** A count of records: "1,000+" above the bound (the API stops counting at `bound` + 1), else the number. */
export function boundedText(count: number, bound: number): string {
  return count > bound ? `${n(bound)}+` : n(count);
}

/** The rows of "To do", in the order of the work (UX plan section 5.6). */
export function todoRows(todo: HomeTodo): TodoRow[] {
  const runs = todo.runs.waiting + todo.runs.held + todo.runs.failed;
  return [
    { kind: 'runs', label: 'Runs that need you', count: runs, text: n(runs), route: '/sync-runs', query: { state: NEEDS_ACTION }, detail: runsText(todo.runs) },
    { kind: 'review', label: 'Records to review', count: todo.to_review, text: boundedText(todo.to_review, todo.bound), route: '/sync-review', query: {}, detail: '' },
    { kind: 'link', label: 'Records to link', count: todo.to_link, text: boundedText(todo.to_link, todo.bound), route: '/records-to-link', query: {}, detail: '' },
    { kind: 'duplicates', label: 'Possible duplicates', count: todo.duplicates, text: n(todo.duplicates), route: '/duplicates', query: {}, detail: '' },
    { kind: 'quality', label: 'Data quality errors', count: todo.quality.errors, text: n(todo.quality.errors), route: '/quality', query: {}, detail: qualityText(todo.quality) },
  ];
}

/** Nothing waits: every count is 0. */
export function nothingToDo(todo: HomeTodo): boolean {
  return todoRows(todo).every((r) => r.count === 0);
}
