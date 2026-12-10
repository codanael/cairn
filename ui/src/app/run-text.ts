import { Run } from './api';
import { Auth } from './auth';

// The words of runs and who manages them, apart from the pages: the Sources pages and the Sync runs pages both use
// them, and neither downloads the other.

const RUN_STATES: Record<Run['state'], string> = {
  open: 'Receiving records',
  loaded: 'Received',
  matching: 'Matching',
  planned: 'Waiting for approval',
  applying: 'Applying',
  done: 'Done',
  held: 'Waiting for approval',
  failed: 'Failed',
  cancelled: 'Cancelled',
};

// What the plan of a run would do, in the order people read it.
const PLAN_WORDS: [string, string][] = [
  ['create', 'to create'],
  ['update', 'to update'],
  ['unchanged', 'unchanged'],
  ['review', 'to review'],
  ['error', 'with an error'],
  ['skip', 'skipped'],
  ['missing', 'missing'],
  ['retire', 'to retire'],
  ['delete', 'to delete'],
];

/** The plan of a run in words: "10 records: 2 to create, 7 unchanged, 1 missing, 1 to retire". Empty without counts. */
export function planText(counts: Record<string, number> | null | undefined): string {
  const c = counts ?? {};
  const parts = PLAN_WORDS.filter(([key]) => (c[key] ?? 0) > 0).map(([key, words]) => `${c[key]} ${words}`);
  if (c['records'] === undefined && parts.length === 0) {
    return '';
  }
  const records = c['records'] ?? 0;
  return `${records} ${records === 1 ? 'record' : 'records'}${parts.length ? ': ' + parts.join(', ') : ''}`;
}

/** True for an administrator or an importer, or for everyone with sign-in off: they approve and cancel runs. */
export function mayManageRuns(auth: Pick<Auth, 'mode' | 'user'>): boolean {
  const roles = auth.user()?.roles ?? [];
  return auth.mode() === 'open' || roles.includes('admin') || roles.includes('importer');
}

/** Why approving or cancelling a run failed, in plain words. */
export function runActionError(id: number, status: number | null, message: string): string {
  if (status === null) {
    return `Run ${id} could not be changed: the server cannot be reached.`;
  }
  if (status === 403) {
    return `You may not change run ${id}${message ? `: ${message}.` : '.'}`;
  }
  if (status === 404) {
    return `Run ${id} no longer exists, or you may not read it.`;
  }
  if (status === 422 && message) {
    return `Run ${id} could not be changed: ${message}.`;
  }
  return `Run ${id} could not be changed: the server answered with an error (${status}).`;
}

export function runStateText(state: Run['state']): string {
  return RUN_STATES[state] ?? state;
}

/** The records of a run, by type: "vm 120, host 8". */
export function countsText(counts: Record<string, number> | null | undefined): string {
  const entries = Object.entries(counts ?? {}).sort(([a], [b]) => a.localeCompare(b));
  return entries.length === 0 ? '—' : entries.map(([type, n]) => `${type} ${n}`).join(', ');
}
