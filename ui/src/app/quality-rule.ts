import { Condition, QualityDay, SearchQuery } from './api';

// Data quality rules (roadmap 6.4, ADR 0056): the words and the queries the pages need. No Angular here, so the unit
// tests need no page.

export type TestFinds = 'errors' | 'valid';

/**
 * The query of the items in error of a rule, as the server builds it (reporting.rule_query): the scope and the test
 * together, or the scope and "not the test" when the test finds the valid items. The columns and the sort of the scope
 * are not read.
 */
export function errorsQuery(scope: SearchQuery, test: Condition, finds: TestFinds): SearchQuery {
  const rest: SearchQuery = { ...scope };
  delete rest.columns;
  delete rest.sort;
  delete rest.where;
  const wrong: Condition = finds === 'errors' ? test : { not: test };
  return { ...rest, where: scope.where ? { and: [scope.where, wrong] } : { and: [wrong] } };
}

/** The scope of a rule as the server keeps it: no columns, no sort. */
export function scopeQuery(query: SearchQuery): SearchQuery {
  const scope: SearchQuery = { ...query };
  delete scope.columns;
  delete scope.sort;
  return scope;
}

/** A place in a rule, as the engine names it in a message: `where.and[1].field`. */
const PLACE = /\b(?:where|class|text|include_obsolete)(?:\.[a-z_]+|\[\d+\])*:\s*/g;

/**
 * Why a rule cannot run, in plain words: the message of the server without the places in the rule that only the
 * engine reads, as a sentence. "the test: where.field: there is no field attr:gone" gives "The test: there is no field
 * attr:gone.".
 */
export function problemText(problem: string | null | undefined): string {
  const text = (problem ?? '').replace(PLACE, '').trim();
  if (!text) {
    return 'The rule cannot run.';
  }
  const sentence = text.charAt(0).toUpperCase() + text.slice(1);
  return /[.!?]$/.test(sentence) ? sentence : `${sentence}.`;
}

/** "12.5 %", or a dash when nothing was checked. */
export function percentText(percent: number | null | undefined): string {
  return percent === null || percent === undefined ? '—' : `${percent.toLocaleString('en', { maximumFractionDigits: 1 })} %`;
}

/** A number, or a dash before the first run. */
export function countText(n: number | null | undefined): string {
  return n === null || n === undefined ? '—' : n.toLocaleString('en');
}

/** "12 of 340 items checked are wrong." */
export function countsSentence(checked: number | null | undefined, errors: number | null | undefined): string {
  if (checked === null || checked === undefined || errors === null || errors === undefined) {
    return 'The rule has not run yet.';
  }
  if (checked === 0) {
    return 'The rule checked no item.';
  }
  return `${errors.toLocaleString('en')} of ${checked.toLocaleString('en')} item${checked === 1 ? '' : 's'} checked ${errors === 1 ? 'is' : 'are'} wrong.`;
}

/** The live count of the editor: "12 of 340 items would be errors." */
export function wouldBeText(errors: number, checked: number): string {
  return `${errors.toLocaleString('en')} of ${checked.toLocaleString('en')} item${checked === 1 ? '' : 's'} would be errors.`;
}

/** The trend of a rule in words: "Errors at each run from 2026-11-12 to 2026-12-11: from 4 to 2." */
export function trendText(days: QualityDay[]): string {
  if (days.length === 0) {
    return 'No run in the last 30 days.';
  }
  const first = days[0];
  const last = days[days.length - 1];
  if (days.length === 1) {
    return `${last.errors} error${last.errors === 1 ? '' : 's'} on ${last.day}.`;
  }
  return `Errors from ${first.day} to ${last.day}: from ${first.errors} to ${last.errors}.`;
}

export const SPARK_WIDTH = 100;
export const SPARK_HEIGHT = 20;

/** The line of a small trend: the errors of each run, the first on the left, 0 at the bottom. Empty with no run. */
export function sparkPath(days: Pick<QualityDay, 'errors'>[]): string {
  if (days.length === 0) {
    return '';
  }
  const max = Math.max(1, ...days.map((d) => d.errors));
  const step = days.length > 1 ? SPARK_WIDTH / (days.length - 1) : 0;
  const pad = 2;
  const h = SPARK_HEIGHT - 2 * pad;
  const points = days.map((d, i) => {
    const x = days.length > 1 ? i * step : SPARK_WIDTH / 2;
    const y = pad + h - (d.errors / max) * h;
    return `${Math.round(x * 10) / 10},${Math.round(y * 10) / 10}`;
  });
  return days.length === 1 ? `M${points[0]} h1` : `M${points.join(' L')}`;
}

/** A code for a new rule, from its name: "Server with no owner" gives "server-with-no-owner". */
export function codeOf(name: string): string {
  return name
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 80)
    .replace(/-+$/, '');
}

export const CODE_PATTERN = /^[a-z0-9]+(-[a-z0-9]+)*$/;

/** The words of a severity. */
export function severityText(severity: string): string {
  return severity === 'high' ? 'High' : severity === 'low' ? 'Low' : 'Medium';
}
