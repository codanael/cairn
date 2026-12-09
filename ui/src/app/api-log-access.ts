import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { Auth } from './auth';

// Who may read the API log, apart from the page: the menu and the routes need it in the first download, the page not.

/** Roles that may read the API log. The API checks them too. */
export const API_LOG_ROLES: readonly string[] = ['admin', 'rssi'];

/** May this user read the API log? Always with sign-in off. */
export function mayReadApiLog(auth: Pick<Auth, 'mode' | 'user'>): boolean {
  return auth.mode() === 'open' || (auth.user()?.roles ?? []).some((r) => API_LOG_ROLES.includes(r));
}

/** Guard of `/api-log`: other users go to the home page. */
export const apiLogReaders: CanActivateFn = () => mayReadApiLog(inject(Auth)) || inject(Router).parseUrl('/');
