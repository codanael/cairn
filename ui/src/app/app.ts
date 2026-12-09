import { Component, computed, effect, inject } from '@angular/core';
import { Title } from '@angular/platform-browser';
import { IsActiveMatchOptions, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { mayReadApiLog } from './api-log-access';
import { Auth } from './auth';
import { statusTitle } from './title';

@Component({
  selector: 'app-root',
  imports: [RouterOutlet, RouterLink, RouterLinkActive],
  template: `
    <a class="skip" href="#content">Skip to the content</a>
    <header class="top">
      <a routerLink="/" class="brand">Cairn</a>
      <span class="tagline">Configuration items and how they relate</span>
      @if (auth.status() === 'ready') {
        <nav aria-label="Main">
          <a routerLink="/" routerLinkActive="current" [routerLinkActiveOptions]="rootMatch" ariaCurrentWhenActive="page">Configuration items</a>
          <a routerLink="/locations" routerLinkActive="current" ariaCurrentWhenActive="page">Locations</a>
          <a routerLink="/organizations" routerLinkActive="current" ariaCurrentWhenActive="page">Organizations</a>
          <a routerLink="/teams" routerLinkActive="current" ariaCurrentWhenActive="page">Teams</a>
          <a routerLink="/people" routerLinkActive="current" ariaCurrentWhenActive="page">People</a>
          <a routerLink="/product-models" routerLinkActive="current" ariaCurrentWhenActive="page">Product models</a>
          <a routerLink="/jobs" routerLinkActive="current" ariaCurrentWhenActive="page">Jobs</a>
          <a routerLink="/data-model" routerLinkActive="current" ariaCurrentWhenActive="page">Data model</a>
          <a routerLink="/lists" routerLinkActive="current" ariaCurrentWhenActive="page">Lists</a>
          <a routerLink="/rights" routerLinkActive="current" ariaCurrentWhenActive="page">Rights</a>
          <a routerLink="/access" routerLinkActive="current" ariaCurrentWhenActive="page">Access</a>
          @if (apiLog()) {
            <a routerLink="/api-log" routerLinkActive="current" ariaCurrentWhenActive="page">API log</a>
          }
        </nav>
      }
      @if (auth.user(); as me) {
        <div class="user">
          <span>{{ auth.displayName() }}</span>
          @if (me.roles.length > 0) {
            <span class="roles">{{ me.roles.join(', ') }}</span>
          }
          <button type="button" class="link" (click)="auth.signOut()">Sign out</button>
        </div>
      }
    </header>
    <main id="content" tabindex="-1">
      @switch (auth.status()) {
        @case ('ready') {
          <router-outlet />
        }
        @case ('no-role') {
          <h1>You have no role in Cairn</h1>
          <p>You are signed in, but your account has no role in Cairn, so you cannot see its data. Ask a Cairn administrator to give you a role.</p>
        }
        @case ('signed-out') {
          <h1>You are signed out</h1>
          <p><button type="button" class="primary" (click)="auth.signInAgain()">Sign in</button></p>
        }
        @case ('error') {
          <h1>Sign-in</h1>
          <p class="message error" role="alert">{{ auth.error() }}</p>
          <p><button type="button" (click)="auth.signInAgain()">Sign in again</button></p>
        }
        @default {
          <p class="message" role="status">Signing in…</p>
        }
      }
    </main>
  `,
})
export class App {
  protected readonly auth = inject(Auth);
  /** The API log is for administrators and the RSSI (and everyone with sign-in off). */
  protected readonly apiLog = computed(() => mayReadApiLog(this.auth));
  /** The list is the current page also with a search or a filter. */
  protected readonly rootMatch: IsActiveMatchOptions = {
    paths: 'exact',
    queryParams: 'ignored',
    fragment: 'ignored',
    matrixParams: 'ignored',
  };

  constructor() {
    // The sign-in pages are not routes of their own: give them a title. Routes set theirs (see CairnTitleStrategy).
    const title = inject(Title);
    effect(() => {
      const own = statusTitle(this.auth.status());
      if (own) {
        title.setTitle(own);
      }
    });
  }
}
