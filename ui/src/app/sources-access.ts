import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { Auth } from './auth';

// Who may add and change sources, apart from the pages: the routes need it in the first download, the pages not.

/** True for an administrator, or for everyone with sign-in off: they add and change sources. */
export function mayChangeSources(auth: Pick<Auth, 'mode' | 'user'>): boolean {
  return auth.mode() === 'open' || (auth.user()?.roles ?? []).includes('admin');
}

/** Guard of the source forms: other users go to the list of sources. */
export const sourceAdmins: CanActivateFn = () => mayChangeSources(inject(Auth)) || inject(Router).parseUrl('/sources');
