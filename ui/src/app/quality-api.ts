import { Injectable } from '@angular/core';
import {
  ExportQualityRuleData,
  QualityFindingPage,
  QualityRule,
  QualityRuleIn,
  QualityRuleList,
  QualityRulePatch,
  QualityRunQueued,
  QualitySummary,
} from './api';
import { createQualityRule } from './api/sdk/createQualityRule.gen';
import { deleteQualityRule } from './api/sdk/deleteQualityRule.gen';
import { exportQualityRule } from './api/sdk/exportQualityRule.gen';
import { getQualityRule } from './api/sdk/getQualityRule.gen';
import { listQualityRules } from './api/sdk/listQualityRules.gen';
import { qualityRuleItems } from './api/sdk/qualityRuleItems.gen';
import { qualitySummary } from './api/sdk/qualitySummary.gen';
import { runQualityRules } from './api/sdk/runQualityRules.gen';
import { updateQualityRule } from './api/sdk/updateQualityRule.gen';
import { Change, changeHeaders, unwrap } from './api.service';
import { ExportedFile } from './search-api';

/** The options of the file of the error list of a rule (see `GET /quality-rules/{code}/export`). */
export type QualityExportOptions = NonNullable<ExportQualityRuleData['query']>;

/**
 * The calls of the data quality pages (roadmap 6.4, ADR 0058), apart from ApiService so that their code stays in the
 * chunk of these pages, loaded on first use. Every count and every list is among the items the user may read; with
 * `organization`, of that organization and the ones below it; with `scope` (the organization scope of the top bar, UX
 * plan step U18), of those organizations, the ones below them and the shared ones.
 */
@Injectable({ providedIn: 'root' })
export class QualityApi {
  /** Every rule, by category and name, with its counts at the last run. */
  rules(organization: string | null, scope?: string[]): Promise<QualityRuleList> {
    return unwrap(() => listQualityRules({ query: { organization, scope } }));
  }

  /** The counts in total, per rule and per organization, and the counts of each run of the last `days` days. */
  summary(organization: string | null, days: number, scope?: string[]): Promise<QualitySummary> {
    return unwrap(() => qualitySummary({ query: { organization, group: 'organization', days, scope } }));
  }

  rule(code: string, organization: string | null = null, scope?: string[]): Promise<QualityRule> {
    return unwrap(() => getQualityRule({ path: { code }, query: { organization, scope } }));
  }

  /** A page of the items that break a rule, by name. */
  items(code: string, organization: string | null, limit: number, offset: number, scope?: string[]): Promise<QualityFindingPage> {
    return unwrap(() => qualityRuleItems({ path: { code }, query: { organization, limit, offset, scope } }));
  }

  create(body: QualityRuleIn, change: Change): Promise<QualityRule> {
    return unwrap(() => createQualityRule({ body, headers: changeHeaders(change) }));
  }

  update(code: string, body: QualityRulePatch, change: Change): Promise<QualityRule> {
    return unwrap(() => updateQualityRule({ path: { code }, body, headers: changeHeaders(change) }));
  }

  remove(code: string, change: Change): Promise<void> {
    return unwrap(() => deleteQualityRule({ path: { code }, headers: changeHeaders(change) })).then(() => undefined);
  }

  /** Run the rules now (administrators). */
  runNow(change: Change): Promise<QualityRunQueued> {
    return unwrap(() => runQualityRules({ headers: changeHeaders(change) }));
  }

  /** The error list of a rule as a file, with the name the server gives. */
  async exportFile(code: string, options: QualityExportOptions): Promise<ExportedFile> {
    let name = '';
    const blob = await unwrap(async () => {
      const reply = await exportQualityRule({ path: { code }, query: options, parseAs: 'blob' });
      name = /filename="([^"]+)"/.exec(reply.response?.headers.get('Content-Disposition') ?? '')?.[1] ?? '';
      return reply;
    });
    return { blob, name: name || `cairn-quality-${code}.${options.format ?? 'csv'}` };
  }
}
