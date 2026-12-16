import { Injectable } from '@angular/core';
import {
  CiSources,
  DecisionIn,
  FileRun,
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
  RunChangeSets,
  RunItem,
  RunItemPage,
  RunPage,
  Source,
  SourceChange,
  SourceIn,
  SourcePatch,
} from './api';
import { approveSyncRun } from './api/sdk/approveSyncRun.gen';
import { cancelSyncRun } from './api/sdk/cancelSyncRun.gen';
import { ciSources } from './api/sdk/ciSources.gen';
import { createSource } from './api/sdk/createSource.gen';
import { decideSyncRecord } from './api/sdk/decideSyncRecord.gen';
import { getFileRun } from './api/sdk/getFileRun.gen';
import { getMapping } from './api/sdk/getMapping.gen';
import { getOwnerRules } from './api/sdk/getOwnerRules.gen';
import { getSource } from './api/sdk/getSource.gen';
import { listIdentificationRules } from './api/sdk/listIdentificationRules.gen';
import { listReconRules } from './api/sdk/listReconRules.gen';
import { listSources } from './api/sdk/listSources.gen';
import { listSyncReview } from './api/sdk/listSyncReview.gen';
import { listSyncRunChangeSets } from './api/sdk/listSyncRunChangeSets.gen';
import { listSyncRunItems } from './api/sdk/listSyncRunItems.gen';
import { listSyncRuns } from './api/sdk/listSyncRuns.gen';
import { planFileRun } from './api/sdk/planFileRun.gen';
import { setFileRunMapping } from './api/sdk/setFileRunMapping.gen';
import { setIdentificationRules } from './api/sdk/setIdentificationRules.gen';
import { setMapping } from './api/sdk/setMapping.gen';
import { setOwnerRules } from './api/sdk/setOwnerRules.gen';
import { setReconRules } from './api/sdk/setReconRules.gen';
import { sourceHistory } from './api/sdk/sourceHistory.gen';
import { unlockCiField } from './api/sdk/unlockCiField.gen';
import { updateSource } from './api/sdk/updateSource.gen';
import { uploadFile } from './api/sdk/uploadFile.gen';
import { Change, changeHeaders, unwrap } from './api.service';

/** A search of runs. */
export interface RunQuery {
  /** Only the runs of this source (its code). */
  source?: string;
  state?: Run['state'];
  /** Only the runs that need a person: waiting for approval, or failed and the newest of their source. */
  needs_action?: boolean;
  limit?: number;
  offset?: number;
}

/** Which records of a run to read. */
export interface RunItemFilter {
  action?: RunItem['action'];
  /** Only the records with an error. */
  errors?: boolean;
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

  /**
   * Approve a planned run that waits for a person: it is planned again and applied. `atomic` (the run of a file):
   * all or nothing.
   */
  approveRun(runId: number, change: Change, atomic = false): Promise<Run> {
    return unwrap(() => approveSyncRun({ query: { run_id: runId, atomic }, headers: changeHeaders(change) }));
  }

  /** One run, or null when the user may not read it. */
  async run(runId: number): Promise<Run | null> {
    const page = await unwrap(() => listSyncRuns({ query: { run_id: runId } }));
    return page.items[0] ?? null;
  }

  /** Send a CSV file to a file source: a run that waits for its mapping. */
  uploadFile(code: string, csv: string, options: { key?: string; full?: boolean }, change: Change): Promise<FileRun> {
    const query = { ...(options.key ? { key: options.key } : {}), ...(options.full ? { full: true } : {}) };
    return unwrap(() => uploadFile({ path: { code }, body: csv, query, headers: changeHeaders(change) }));
  }

  /** The run of a file: its columns, first rows and mapping. */
  fileRun(runId: number): Promise<FileRun> {
    return unwrap(() => getFileRun({ query: { run_id: runId } }));
  }

  /** Map the columns of a file; `save` also keeps the mapping on the source (administrators only). */
  setFileMapping(runId: number, rows: MappingRow[], save: boolean, change: Change): Promise<FileRun> {
    return unwrap(() =>
      setFileRunMapping({ query: { run_id: runId }, body: { rows, save }, headers: changeHeaders(change) }),
    );
  }

  /** Check the file: the server plans its run, and the plan waits for the person. */
  planFile(runId: number, change: Change): Promise<Run> {
    return unwrap(() => planFileRun({ query: { run_id: runId }, headers: changeHeaders(change) }));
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

  /** The plan of a run: its records with their action; `filter`: only one action, or only the records with an error. */
  runItems(runId: number, limit = 200, offset = 0, filter: RunItemFilter = {}): Promise<RunItemPage> {
    return unwrap(() => listSyncRunItems({ query: { run_id: runId, limit, offset, ...filter } }));
  }

  /** The change sets a run wrote, with the items each one changed. */
  runChangeSets(runId: number): Promise<RunChangeSets> {
    return unwrap(() => listSyncRunChangeSets({ query: { run_id: runId } }));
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
