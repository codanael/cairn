import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { Rights } from './rights';

// Who may create and change data quality rules, apart from the pages: the routes need it in the first download, the
// pages not. An administrator, or everyone with sign-in off (`Rights.isAdmin`); the API still decides.

/** Guard of the rule editor: other users go to the Data quality page. */
export const qualityAdmins: CanActivateFn = () => inject(Rights).isAdmin() || inject(Router).parseUrl('/quality');
