import { Injectable } from '@angular/core';
import {
  Run,
  RunPage,
  Source,
  SourceChange,
  SourceIn,
  SourcePatch,
  createSource,
  getSource,
  listSources,
  listSyncRuns,
  sourceHistory,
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

/** The calls of the Sources page (ADR 0027): sources, their history and their runs. */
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
}
