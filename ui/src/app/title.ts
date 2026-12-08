import { Component, Injectable, inject } from '@angular/core';
import { Title } from '@angular/platform-browser';
import { RouterStateSnapshot, TitleStrategy } from '@angular/router';
import { Auth, AuthStatus } from './auth';

/** The page title when the sign-in shows its own page instead of the route; null when the route decides. */
export function statusTitle(status: AuthStatus): string | null {
  switch (status) {
    case 'ready':
      return null;
    case 'no-role':
      return 'No access · Cairn';
    case 'signed-out':
      return 'Signed out · Cairn';
    case 'error':
      return 'Sign-in failed · Cairn';
    default:
      return 'Signing in · Cairn';
  }
}

/**
 * The route's title, unless the sign-in shows its own page. The sign-in ends before the first navigation, so the
 * router would otherwise put the route's title over the no-role or error page. `App` sets it on later changes.
 */
@Injectable({ providedIn: 'root' })
export class CairnTitleStrategy extends TitleStrategy {
  private readonly title = inject(Title);
  private readonly auth = inject(Auth);

  override updateTitle(snapshot: RouterStateSnapshot): void {
    const title = statusTitle(this.auth.status()) ?? this.buildTitle(snapshot);
    if (title !== undefined) {
      this.title.setTitle(title);
    }
  }
}

/** The callback and signed-out pages: `App` shows their content from the sign-in state; they only need a route. */
@Component({ selector: 'app-sign-in-page', template: '' })
export class SignInPage {}
