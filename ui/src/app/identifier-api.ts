import { Injectable } from '@angular/core';
import {
  DuplicatesReport,
  UniquenessRule,
  UniquenessRuleChange,
  UniquenessRuleIn,
  createUniquenessRule,
  deleteUniquenessRule,
  duplicates,
  listUniquenessRules,
  uniquenessRuleHistory,
} from './api';
import { Change, changeHeaders, unwrap } from './api.service';

/**
 * The calls of the uniqueness rules page and the duplicates report (ADR 0023), apart from ApiService so that their
 * code stays in the chunk of the catalog pages, loaded on first use. The identifiers of one item come with the item
 * and are saved with it, through ApiService.
 */
@Injectable({ providedIn: 'root' })
export class IdentifierApi {
  /** Every uniqueness rule, by class. */
  uniquenessRules(): Promise<UniquenessRule[]> {
    return unwrap(() => listUniquenessRules());
  }

  /** Add a rule (administrators only). 422 when values are shared already. */
  createUniquenessRule(body: UniquenessRuleIn, change: Change): Promise<UniquenessRule> {
    return unwrap(() => createUniquenessRule({ body, headers: changeHeaders(change) }));
  }

  /** Delete a rule (administrators only). */
  deleteUniquenessRule(id: number, change: Change): Promise<void> {
    return unwrap(() => deleteUniquenessRule({ path: { rule_id: id }, headers: changeHeaders(change) })).then(() => undefined);
  }

  /** The latest changes of the rules, newest first. */
  uniquenessRuleHistory(limit = 20): Promise<UniquenessRuleChange[]> {
    return unwrap(() => uniquenessRuleHistory({ query: { limit } }));
  }

  /** Pairs of items that may be the same thing, among the items the user may read; `cls` limits it to a class. */
  duplicates(cls: string | null, limit: number, offset: number): Promise<DuplicatesReport> {
    return unwrap(() => duplicates({ query: { ...(cls ? { class: cls } : {}), limit, offset } }));
  }
}
