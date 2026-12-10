import { Injectable } from '@angular/core';
import {
  CiSources,
  DecisionIn,
  IdentRule,
  IdentRuleIn,
  Mapping,
  MappingRow,
  OwnerRuleIn,
  OwnerRules,
  ReconRule,
  ReconRuleIn,
  ReviewPage,
  ReviewRecord,
  Run,
  RunItemPage,
  RunPage,
  Source,
  SourceChange,
  SourceIn,
  SourcePatch,
  approveSyncRun,
  cancelSyncRun,
  ciSources,
  createSource,
  decideSyncRecord,
  getMapping,
  getOwnerRules,
  getSource,
  listIdentificationRules,
  listReconRules,
  listSources,
  listSyncReview,
  listSyncRunItems,
  listSyncRuns,
  setIdentificationRules,
  setMapping,
  setOwnerRules,
  setReconRules,
  sourceHistory,
  unlockCiField,
  updateSource,
} from './api';
import { Change, changeHeaders, unwrap } from './api.service';

/** A search of runs. */
export interface RunQuery {
  /** Only the runs of this source (its code). */
  source?: string;
  state?: Run['state'];
  limit?: number;
  offset?: number;
}

/** A search of the review queue. */
export interface ReviewQuery {
  source?: string;
  status?: 'ambiguous' | 'conflict' | 'unmatched';
  limit?: number;
  offset?: number;
}

/**
 * The calls of the Sources pages (ADR 0028, 0029, 0030): sources, their history, runs, mappings, rules, the review, and
 * which source wins.
 */
@Injectable({ providedIn: 'root' })
export class ReconApi {
  /** Every source, by code. */
  sources(): Promise<Source[]> {
    return unwrap(() => listSources());
  }

  source(code: string): Promise<Source> {
    return unwrap(() => getSource({ path: { code } }));
  }

  /** Add a source (administrators only). */
  createSource(body: SourceIn, change: Change): Promise<Source> {
    return unwrap(() => createSource({ body, headers: changeHeaders(change) }));
  }

  /** Change a source (administrators only); only the fields sent change. */
  updateSource(code: string, body: SourcePatch, change: Change): Promise<Source> {
    return unwrap(() => updateSource({ path: { code }, body, headers: changeHeaders(change) }));
  }

  /** The changes of a source and of its settings, newest first (administrators only). */
  sourceHistory(code: string): Promise<SourceChange[]> {
    return unwrap(() => sourceHistory({ path: { code } }));
  }

  /** Runs the user may read, newest first. */
  runs(query: RunQuery): Promise<RunPage> {
    return unwrap(() => listSyncRuns({ query }));
  }

  /** Approve a planned run that waits for a person: it is planned again and applied. */
  approveRun(runId: number, change: Change): Promise<Run> {
    return unwrap(() => approveSyncRun({ query: { run_id: runId }, headers: changeHeaders(change) }));
  }

  /** Give up a run that is not finished; a run that is applying stops after its current batch. */
  cancelRun(runId: number, change: Change): Promise<Run> {
    return unwrap(() => cancelSyncRun({ query: { run_id: runId }, headers: changeHeaders(change) }));
  }

  /** How the records of a source become the fields of items. */
  mapping(code: string): Promise<Mapping> {
    return unwrap(() => getMapping({ path: { code } }));
  }

  /** Replace the mapping of a source (administrators only). */
  setMapping(code: string, rows: MappingRow[], version: number | null, change: Change): Promise<Mapping> {
    return unwrap(() => setMapping({ path: { code }, body: { rows, version }, headers: changeHeaders(change) }));
  }

  /** The owner rules of a source, in order. */
  ownerRules(code: string): Promise<OwnerRules> {
    return unwrap(() => getOwnerRules({ path: { code } }));
  }

  /** Replace the owner rules of a source (administrators only). */
  setOwnerRules(code: string, rules: OwnerRuleIn[], change: Change): Promise<OwnerRules> {
    return unwrap(() => setOwnerRules({ path: { code }, body: { rules }, headers: changeHeaders(change) }));
  }

  /** Every identification rule, by class and order. */
  identificationRules(): Promise<IdentRule[]> {
    return unwrap(() => listIdentificationRules());
  }

  /** Replace the identification rules of a class (administrators only); returns every rule. */
  setIdentificationRules(classCode: string, rules: IdentRuleIn[], change: Change): Promise<IdentRule[]> {
    return unwrap(() => setIdentificationRules({ path: { code: classCode }, body: { rules }, headers: changeHeaders(change) }));
  }

  /** The plan of a run: its records with their action. */
  runItems(runId: number, limit = 200, offset = 0): Promise<RunItemPage> {
    return unwrap(() => listSyncRunItems({ query: { run_id: runId, limit, offset } }));
  }

  /** Records that wait for a person. */
  review(query: ReviewQuery): Promise<ReviewPage> {
    return unwrap(() => listSyncReview({ query }));
  }

  /** Decide about a record of the review queue. */
  decide(recordId: number, body: DecisionIn, change: Change): Promise<ReviewRecord> {
    return unwrap(() => decideSyncRecord({ path: { record_id: recordId }, body, headers: changeHeaders(change) }));
  }

  /** Which source wins: every rule. */
  reconRules(): Promise<ReconRule[]> {
    return unwrap(() => listReconRules());
  }

  /** Replace every "which source wins" rule (administrators only); returns every rule. */
  setReconRules(rules: ReconRuleIn[], change: Change): Promise<ReconRule[]> {
    return unwrap(() => setReconRules({ body: { rules }, headers: changeHeaders(change) }));
  }

  /** What the sources say about an item. */
  ciSources(ciId: string): Promise<CiSources> {
    return unwrap(() => ciSources({ path: { ci_id: ciId } }));
  }

  /** Unlock a field set by hand: the next source's value is written. */
  unlock(ciId: string, attr: string, change: Change): Promise<CiSources> {
    return unwrap(() => unlockCiField({ path: { ci_id: ciId, attr }, headers: changeHeaders(change) }));
  }
}
