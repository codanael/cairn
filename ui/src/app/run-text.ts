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

/** "1,204". */
function n(value: number): string {
  return value.toLocaleString('en');
}

/** The records a run received, in all: the sum of its counts by type. */
export function receivedTotal(received: Record<string, number> | null | undefined): number {
  return Object.values(received ?? {}).reduce((sum, v) => sum + (typeof v === 'number' ? v : 0), 0);
}

/** Why a run needs a person (the filter "Needs action" of Sync runs), in words; null when it needs nobody. */
export function needText(r: Pick<Run, 'state' | 'stop_reason'>): string | null {
  if (r.state === 'planned' || r.state === 'held') {
    return r.stop_reason ? 'held by the safety stop' : 'waiting for approval';
  }
  return r.state === 'failed' ? 'failed' : null;
}

// What the apply step wrote, in the order people read it (the words of the sentence of a run).
const DONE_WORDS: [string, string][] = [
  ['created', 'created'],
  ['updated', 'changed'],
  ['retired', 'retired'],
  ['deleted', 'deleted'],
  ['failed', 'with an error'],
];

// What the plan would do, in the words of the sentence of a run.
const PLAN_SENTENCE: [string, string][] = [
  ['create', 'to create'],
  ['update', 'to change'],
  ['missing', 'missing'],
  ['retire', 'to retire'],
  ['delete', 'to delete'],
  ['review', 'to review'],
  ['error', 'with an error'],
];

function parts(counts: Record<string, number> | null | undefined, words: [string, string][]): string[] {
  const c = counts ?? {};
  return words.filter(([key]) => (c[key] ?? 0) > 0).map(([key, w]) => `${n(c[key])} ${w}`);
}

function end(text: string): string {
  const t = text.trim();
  return /[.!?]$/.test(t) ? t : `${t}.`;
}

/**
 * The run in one sentence, at the top of its page (UX plan section 5.6): "1,204 records: 12 to create, 40 to change,
 * 3 missing. Held: more than 10% of the records are missing." The records come from what the run received; the rest
 * from its plan, its result or its message.
 */
export function runSummary(r: Pick<Run, 'state' | 'received' | 'counts' | 'stop_reason' | 'message' | 'progress'>): string {
  const total = (r.counts ?? {})['records'] ?? receivedTotal(r.received);
  const records = `${n(total)} ${total === 1 ? 'record' : 'records'}`;
  switch (r.state) {
    case 'open':
      return `Receiving records: ${records} so far.`;
    case 'loaded':
    case 'matching':
      return `${records}, received. Cairn is matching them with the items.`;
    case 'planned':
    case 'held': {
      const plan = parts(r.counts, PLAN_SENTENCE);
      const head = plan.length ? `${records}: ${plan.join(', ')}.` : `${records}: nothing to change.`;
      return r.stop_reason ? `${head} Held: ${end(r.stop_reason)}` : `${head} It waits for approval.`;
    }
    case 'applying':
      return r.progress ? `${records}. Applying: batch ${r.progress.done} of ${r.progress.total}.` : `${records}. Applying.`;
    case 'done': {
      const done = parts(r.counts, DONE_WORDS);
      return done.length ? `${records}: ${done.join(', ')}.` : `${records}: nothing changed.`;
    }
    case 'failed':
      return r.message ? `${records}. The run failed: ${end(r.message)}` : `${records}. The run failed.`;
    case 'cancelled':
      return `${records}. The run was cancelled.`;
  }
}
