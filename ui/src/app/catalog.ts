import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { ApiError } from './api.service';
import { Auth } from './auth';
import { saveErrorText } from './edit';

/** Roles that may change manufacturers and product models (ADR 0021). The API decides; the UI only hides. */
export const CATALOG_WRITER_ROLES: readonly string[] = ['admin', 'importer'];

/** True when the user may change manufacturers and product models: always with sign-in off. */
export function mayChangeCatalog(auth: Pick<Auth, 'mode' | 'user'>): boolean {
  return auth.mode() === 'open' || (auth.user()?.roles ?? []).some((r) => CATALOG_WRITER_ROLES.includes(r));
}

/** Guard of the product model form: other users go to the list of product models. */
export const catalogWriters: CanActivateFn = () => mayChangeCatalog(inject(Auth)) || inject(Router).parseUrl('/product-models');

/** A failed save in words; `taken` says what to do when the name or the code is used already. */
export function catalogSaveError(e: unknown, what: string, taken: string): string {
  const status = e instanceof ApiError ? e.status : null;
  const detail = e instanceof ApiError ? e.message : '';
  if (status === 409 && detail === 'already exists') {
    return `${what} could not be saved: ${taken}`;
  }
  return saveErrorText(status, detail, what);
}

/** The text of a date field as the value to send: empty means "not known" (`null`). */
export function dateOrNull(text: string): string | null {
  return text.trim() || null;
}

/** Why the dates of a model cannot be saved, or null. The same order as the database checks. */
export function datesProblem(sale: string, support: string, extended: string): string | null {
  if (sale && support && sale > support) {
    return 'The end of sale must not be after the end of support.';
  }
  if (support && extended && support > extended) {
    return 'The end of extended support must not be before the end of support.';
  }
  return null;
}

