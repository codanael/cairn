import { Injector } from '@angular/core';
import { ParamMap } from '@angular/router';
import { CiSummary, Condition, JsonValue, SearchQuery } from './api';
import { MY_ITEMS_QUERY } from './home-blocks';
import { OrgScope } from './org-scope';
import { ApiService } from './api.service';
import { criticalityOf, eolStatusOf } from './format';
import { BuiltInView, ListFilters, ListPage, MORE_PARAM, SAVED_VIEW, VIEW_NAMES, VIEW_PARAM, ViewPage, viewOf } from './items-view';
import { SavedQueriesApi } from './saved-queries-api';
import { SearchApi } from './search-api';
import { cellText, columnLabel } from './search-cells';
import { fromAddress } from './search-query';

// The run of a view of the item list (UX plan step U9), loaded on first use: the item list itself only knows the
// names of the views (`items-view.ts`). A view is a query of the filter engine; the filters of the list narrow it.


/** The query of a built-in view. "Changed this week": the items changed in the last 7 days, the latest first. */
export const VIEW_QUERIES: Readonly<Record<Exclude<BuiltInView, 'all'>, SearchQuery>> = {
  mine: MY_ITEMS_QUERY,
  changed: {
    v: 1,
    where: { not: { field: 'updated_at', op: 'older_than', value: 'P7D' } },
    sort: [{ field: 'updated_at', dir: 'desc' }],
  },
};

/** The columns of the table of the list, asked from the engine whatever columns a saved search shows. */
export const COLUMNS = ['name', 'class', 'lifecycle', 'criticality', 'organization', 'eol_status', 'end_of_support', 'created_at', 'updated_at'];

/** The columns of the table of the list, in their order, when none is chosen ("Columns" starts from them). */
export const LIST_COLUMNS: readonly string[] = ['name', 'class', 'lifecycle', 'criticality', 'organization', 'eol_status', 'updated_at'];

/** The query of the view with the filters of the list: each filter set is one more condition. */
export function withFilters(base: SearchQuery, f: ListFilters): SearchQuery {
  const tests: Condition[] = [];
  let cls = base.class ?? null;
  let text = base.text ?? null;
  if (f.q && f.everywhere) {
    text = text ? `${text} ${f.q}` : f.q;
  } else if (f.q) {
    tests.push({ field: 'name', op: 'contains', value: f.q });
  }
  if (f.cls && !cls) {
    cls = f.cls;
  } else if (f.cls) {
    tests.push({ field: 'class', op: 'eq', value: f.cls });
  }
  if (f.organization) {
    tests.push({ field: 'organization', op: 'eq', value: f.organization, ...(f.withSubs ? { subtree: true } : {}) });
  }
  if (f.scope?.length) {
    // As `scope` of the item list API: the organizations of the scope with those under them, and the shared ones.
    tests.push({
      or: [
        ...f.scope.map((id) => ({ field: 'organization', op: 'eq' as const, value: id, subtree: true })),
        ...(f.shared ?? []).map((id) => ({ field: 'organization', op: 'eq' as const, value: id })),
      ],
    });
  }
  if (f.criticality) {
    tests.push({ field: 'criticality', op: 'eq', value: f.criticality });
  }
  if (f.eolStatus) {
    tests.push({ field: 'eol_status', op: 'eq', value: f.eolStatus });
  }
  if (f.productModel) {
    tests.push({
      or: [
        { field: 'product_model', op: 'eq', value: f.productModel },
        { field: 'os_model', op: 'eq', value: f.productModel },
      ],
    });
  }
  const all = base.where ? [base.where, ...tests] : tests;
  return {
    ...base,
    class: cls,
    text,
    where: all.length === 0 ? null : all.length === 1 ? all[0] : { and: all },
    columns: COLUMNS,
    include_obsolete: !!base.include_obsolete || f.showRetired,
  };
}

/** A row of the engine as a row of the list. */
export function rowOf(id: string, cells: Record<string, JsonValue>): CiSummary {
  const text = (key: string): string | null => (typeof cells[key] === 'string' ? (cells[key] as string) : null);
  const org = cells['organization'] as { name?: unknown } | null | undefined;
  return {
    id,
    name: text('name') ?? '',
    class: text('class') ?? '',
    lifecycle: text('lifecycle') ?? '',
    criticality: text('criticality') as CiSummary['criticality'],
    organization_name: typeof org?.name === 'string' ? org.name : null,
    eol_status: (text('eol_status') ?? undefined) as CiSummary['eol_status'],
    end_of_support: text('end_of_support'),
    created_at: text('created_at') ?? '',
    updated_at: text('updated_at') ?? '',
  };
}


/** The name of a view and its query: a built-in view, or a saved search read from the server. */
export async function viewQuery(view: string, injector: Injector): Promise<{ name: string; saved: string | null; query: SearchQuery }> {
  if (view.startsWith(SAVED_VIEW)) {
    const code = view.slice(SAVED_VIEW.length);
    const saved = await injector.get(SavedQueriesApi).get(code);
    return { name: saved.name, saved: code, query: saved.query };
  }
  const key = view as Exclude<BuiltInView, 'all'>;
  return { name: VIEW_NAMES[key], saved: null, query: VIEW_QUERIES[key] };
}

/**
 * The parts of the list that only the engine knows (`?query=`): the conditions, the columns and the date. A date of
 * null is "today", also for a view that is a saved search with a date.
 */
export type MoreQuery = Pick<SearchQuery, 'where' | 'columns' | 'at'>;

/** The parts of `?query=` the list uses, or null for none; throws an `AddressError` when the value is not a query. */
export function moreOf(text: string | null): MoreQuery | null {
  const query = fromAddress(text);
  if (!query) {
    return null;
  }
  const out: MoreQuery = {};
  if (query.where) {
    out.where = query.where;
  }
  if (query.columns?.length) {
    out.columns = query.columns;
  }
  if (query.at !== undefined) {
    out.at = query.at || null;
  }
  return Object.keys(out).length > 0 ? out : null;
}

/**
 * The query of the list: the view (or "All items") narrowed by the filters of the list and by the conditions of
 * "More filters", as of its date. The engine is asked for the columns of the table and the chosen ones.
 */
export function listQuery(base: SearchQuery, filters: ListFilters, more: MoreQuery | null): SearchQuery {
  const query = withFilters(base, filters);
  if (!more) {
    return query;
  }
  const where = more.where ? (query.where ? { and: [query.where, more.where] } : more.where) : query.where;
  return {
    ...query,
    where,
    columns: more.columns ? [...new Set([...more.columns, ...COLUMNS])] : COLUMNS,
    ...(more.at !== undefined ? { at: more.at } : {}),
  };
}

/** The base query of a view: "All items" (null) is every item. */
export async function baseOf(view: string | null, injector: Injector): Promise<{ name: string; saved: string | null; query: SearchQuery }> {
  return view ? viewQuery(view, injector) : { name: VIEW_NAMES.all, saved: null, query: { v: 1 } };
}

/** The list of an address of the item list: its view (null for "All items"), its filters and `?query=`. */
export function listOf(params: ParamMap): { view: string | null; filters: ListFilters; more: string | null } {
  return {
    view: viewOf(params.get(VIEW_PARAM)),
    filters: {
      q: params.get('q') ?? '',
      everywhere: params.get('in') === 'everywhere',
      cls: params.get('class') ?? '',
      organization: params.get('organization') ?? '',
      withSubs: params.get('sub') !== 'no',
      criticality: criticalityOf(params.get('criticality')) ?? '',
      eolStatus: eolStatusOf(params.get('eol_status')) ?? '',
      productModel: params.get('product_model') ?? '',
      showRetired: params.get('retired') === 'show',
    },
    more: params.get(MORE_PARAM),
  };
}

/** A page of the list of an address: its view, narrowed by the filters of the list and by `?query=`. */
export async function runView(params: ParamMap, limit: number, offset: number, injector: Injector): Promise<ViewPage> {
  const { view, filters: own, more: moreText } = listOf(params);
  const scope = injector.get(OrgScope);
  const filters: ListFilters = { ...own, scope: scope.ids(), shared: scope.sharedIds() };
  const more = moreOf(moreText);
  const { name, saved, query: base } = await baseOf(view, injector);
  const query = listQuery(base, filters, more);
  const found = await injector.get(SearchApi).search(query, limit, offset);
  const page: ListPage = { items: found.items.map((i) => rowOf(i.id, i.cells)), total: found.total, limit: found.limit, offset: found.offset, at: query.at ?? null };
  const chosen = more?.columns;
  if (chosen) {
    // The labels and the texts of the chosen columns: from the fields of the class of the query.
    const fields = await injector.get(SearchApi).fields(query.class || 'ci').catch(() => []);
    const classes = await injector.get(ApiService).classes().catch(() => []);
    const classLabel = (code: string) => classes.find((c) => c.code === code)?.label ?? code;
    page.columns = chosen;
    page.labels = Object.fromEntries(chosen.map((c) => [c, columnLabel(c, fields)]));
    page.items = page.items.map((row, n) => ({
      ...row,
      cells: Object.fromEntries(chosen.map((c) => [c, cellText(c, found.items[n].cells[c], fields, classLabel)])),
    }));
  }
  return { name, saved, page };
}
