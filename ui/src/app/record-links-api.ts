import { Injectable } from '@angular/core';
import { CiPage, RecordLink, RecordLinks, RecordSeen, ReviewRecord, Source, SourceRecordItem, SourceRecordPage } from './api';
import { addRecordLinks } from './api/sdk/addRecordLinks.gen';
import { ciRecordLinks } from './api/sdk/ciRecordLinks.gen';
import { decideSyncRecord } from './api/sdk/decideSyncRecord.gen';
import { listCis } from './api/sdk/listCis.gen';
import { listLookupLists } from './api/sdk/listLookupLists.gen';
import { listSourceRecords } from './api/sdk/listSourceRecords.gen';
import { listSources } from './api/sdk/listSources.gen';
import { removeLinkRefusal } from './api/sdk/removeLinkRefusal.gen';
import { removeRecordLink } from './api/sdk/removeRecordLink.gen';
import { Change, changeHeaders, unwrap } from './api.service';

// Links from a record of a delivery tool (a Git repository, a Sonar project, a package) to an item (roadmap 8.2,
// ADR 0050): the calls and the texts that the "Linked records" section of the item page and the page "Records to link"
// share. Both load this file on first use.

/** A search of the records of the sources. */
export interface RecordQuery {
  source?: string;
  q?: string;
  filter?: 'all' | 'to_link' | 'ignored';
  limit?: number;
  offset?: number;
}

/** The calls of the linked records. */
@Injectable({ providedIn: 'root' })
export class RecordLinksApi {
  links(ciId: string): Promise<RecordLinks> {
    return unwrap(() => ciRecordLinks({ path: { ci_id: ciId } }));
  }

  add(ciId: string, recordIds: number[], role: string, change: Change): Promise<RecordLinks> {
    return unwrap(() =>
      addRecordLinks({ path: { ci_id: ciId }, body: { record_ids: recordIds, role }, headers: changeHeaders(change) }),
    );
  }

  remove(ciId: string, recordId: number, wrong: boolean, change: Change): Promise<RecordLinks> {
    return unwrap(() =>
      removeRecordLink({ path: { ci_id: ciId, record_id: recordId }, query: { wrong }, headers: changeHeaders(change) }),
    );
  }

  removeRefusal(ciId: string, recordId: number, change: Change): Promise<RecordLinks> {
    return unwrap(() => removeLinkRefusal({ path: { ci_id: ciId, record_id: recordId }, headers: changeHeaders(change) }));
  }

  records(query: RecordQuery): Promise<SourceRecordPage> {
    return unwrap(() => listSourceRecords({ query }));
  }

  sources(): Promise<Source[]> {
    return unwrap(() => listSources());
  }

  /** Ignore a record, or stop ignoring it (the decision of the review queue). */
  decide(recordId: number, decision: 'ignore' | 'clear', change: Change): Promise<ReviewRecord> {
    return unwrap(() => decideSyncRecord({ path: { record_id: recordId }, body: { decision }, headers: changeHeaders(change) }));
  }

  /** The roles a link may take: the active values of the list `record_link_role`, in their order. */
  async roles(): Promise<{ code: string; label: string }[]> {
    const lists = await unwrap(() => listLookupLists());
    const values = lists.find((l) => l.code === 'record_link_role')?.values ?? [];
    return values
      .filter((v) => v.active)
      .sort((a, b) => a.sort_order - b.sort_order)
      .map((v) => ({ code: v.code, label: v.label }));
  }

  /** Items by a part of their name, to link a record to. */
  items(q: string): Promise<CiPage> {
    return unwrap(() => listCis({ query: { q, limit: 10 } }));
  }
}

/** The sources a record can be linked from: every source but the edits by hand. */
export function linkableSources(sources: Source[]): Source[] {
  return sources.filter((s) => s.kind !== 'manual');
}

/** The role that most likely fits a record of this type, or '' when none does. */
export function roleFor(recordType: string, roles: readonly string[]): string {
  const t = recordType.toLowerCase();
  const guess = /repo|git/.test(t)
    ? 'source_code'
    : /sonar|quality|project/.test(t)
      ? 'quality'
      : /scan|cve|vuln/.test(t)
        ? 'scan'
        : /package|artifact|build|image/.test(t)
          ? 'package'
          : /workload|deploy|pod|instance|jar/.test(t)
            ? 'runtime'
            : '';
  return roles.includes(guess) ? guess : '';
}

/** How a link was made: "Linked by ana on 2026-12-03". */
export function methodText(l: Pick<RecordLink, 'method' | 'linked_by' | 'linked_at'>): string {
  const day = l.linked_at.slice(0, 10);
  switch (l.method) {
    case 'manual':
      return `Linked by ${l.linked_by} on ${day}`;
    case 'suggestion':
      return `Suggested, accepted by ${l.linked_by} on ${day}`;
    case 'rule':
      return `Linked by a rule on ${day}`;
    default:
      return `Found from another link on ${day}`;
  }
}

/** The name of a record: the name its mapping or its data gives, else its key. */
export function recordName(key: string, seen: RecordSeen | null | undefined): string {
  const fromData = seen?.summary?.['name'];
  return seen?.name ?? (typeof fromData === 'string' && fromData ? fromData : key);
}

/** When the source last sent a record, or that it no longer sends it. */
export function seenText(seen: RecordSeen | null | undefined): string {
  if (!seen) return 'Not shown to you';
  const day = seen.last_seen_at.slice(0, 10);
  return seen.gone ? `No longer sent, last seen ${day}` : `Last seen ${day}`;
}

/** The other items a record is linked to: "Linked to payments-api, payments-batch". */
export function linkedToText(r: SourceRecordItem): string | null {
  const names = [r.item?.name, ...r.links.map((l) => l.item?.name)].filter((n): n is string => !!n);
  const unique = [...new Set(names)];
  return unique.length > 0 ? `Linked to ${unique.join(', ')}` : null;
}

/** The fields of a summary as "key: value" lines, without the name and the address (shown apart). */
export function summaryLines(seen: RecordSeen | null | undefined): string[] {
  const summary = seen?.summary ?? {};
  return Object.entries(summary)
    .filter(([k]) => !['name', 'url', 'web_url', 'html_url'].includes(k))
    .map(([k, v]) => `${k}: ${String(v)}`);
}
