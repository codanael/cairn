import { InjectionToken, Injector } from '@angular/core';
import { ParamMap } from '@angular/router';
import { CiSummary } from './api';
import { Profile } from './profile';

// The views of the item list (UX plan idea 8, step U9): "All items", the built-in views and the saved searches. The
// item list is in the first download: this file holds only names and small functions. The queries of the views and
// their run are in `items-view-run.ts`, the view picker in `items-view-picker.ts`, both loaded on first use.

/** The address key of the view: `?view=mine`, `?view=saved:linux-servers`. */
export const VIEW_PARAM = 'view';
/**
 * The address key of the parts of the list that only the filter engine knows (UX plan step U10): the conditions of
 * "More filters", the columns and "As of a date", as a query of the engine (the format of `/search?query=`).
 */
export const MORE_PARAM = 'query';
/** The view of a saved search: `saved:` and its code. */
export const SAVED_VIEW = 'saved:';

/** The views built into Cairn, by their key in the address. */
export type BuiltInView = 'all' | 'mine' | 'changed';

export const VIEW_NAMES: Readonly<Record<BuiltInView, string>> = {
  all: 'All items',
  mine: 'My items',
  changed: 'Changed this week',
};

/**
 * The address keys of the list (before the views). An address with one of them is a link to a list already chosen:
 * it opens as it did, with no default view.
 */
const LIST_KEYS: readonly string[] = [VIEW_PARAM, 'q', 'in', 'class', 'organization', 'sub', 'criticality', 'eol_status', 'product_model', 'retired', MORE_PARAM, 'offset'];

/** The address names no list: the default view of the person applies. */
export function namesNoList(keys: readonly string[]): boolean {
  return !keys.some((k) => LIST_KEYS.includes(k));
}

/**
 * The default view of a person, from their profiles (UX plan section 5.2): "My items" for an editor, "Changed this
 * week" for data care, "All items" for the others. A person with several profiles gets the first of this order.
 * "My items" needs a person who signed in: with sign-in off the profile is "everything", so "All items".
 */
export function defaultView(profiles: readonly Profile[]): BuiltInView {
  if (profiles.includes('editor')) {
    return 'mine';
  }
  return profiles.includes('data-care') ? 'changed' : 'all';
}

/** A view of the address: a built-in view, `saved:<code>`, or null when the value is not a view ("All items"). */
export function viewOf(value: string | null): string | null {
  if (!value) {
    return null;
  }
  if (Object.hasOwn(VIEW_NAMES, value)) {
    return value === 'all' ? null : value;
  }
  return value.startsWith(SAVED_VIEW) && value.length > SAVED_VIEW.length ? value : null;
}

/** The filters of the item list, as its address holds them. */
export interface ListFilters {
  q: string;
  everywhere: boolean;
  cls: string;
  organization: string;
  withSubs: boolean;
  criticality: string;
  eolStatus: string;
  productModel: string;
  showRetired: boolean;
  /** The organization scope of the top bar (UX plan step U18), not in the keys of the list: empty for none. */
  scope?: readonly string[];
  /** The shared organizations, always shown with a scope. */
  shared?: readonly string[];
}

/** A row of the list; with chosen columns, the other cells as text, by column. */
export type ListRow = CiSummary & { cells?: Record<string, string> };

/** A page of the list. A page of the engine names its chosen columns and their labels, and its date (`at`). */
export interface ListPage {
  items: ListRow[];
  total: number;
  limit: number;
  offset: number;
  columns?: string[];
  labels?: Record<string, string>;
  at?: string | null;
}

/** What a view shows: its name, the code of its saved search (if it is one) and a page of its items. */
export interface ViewPage {
  name: string;
  saved: string | null;
  page: ListPage;
}

/**
 * The run of a view (`runView` of `items-view-run.ts`): the list of the address (its view, its filters and `?query=`),
 * one page of it.
 */
export type RunView = (params: ParamMap, limit: number, offset: number, injector: Injector) => Promise<ViewPage>;

/**
 * The item list, for the view picker inside it: the picker hands it the run of the views, so that this code comes in
 * the chunk of the picker. (A dynamic `import()` in the item list would add about 4 kB of framework code to the
 * first download.)
 */
export interface ViewHost {
  useRunner(run: RunView): void;
}

export const VIEW_HOST = new InjectionToken<ViewHost>('ViewHost');
