import { Component } from '@angular/core';
import { IsActiveMatchOptions, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';

@Component({
  selector: 'app-root',
  imports: [RouterOutlet, RouterLink, RouterLinkActive],
  template: `
    <a class="skip" href="#content">Skip to the content</a>
    <header class="top">
      <a routerLink="/" class="brand">Cairn</a>
      <span class="tagline">Configuration items and how they relate</span>
      <nav aria-label="Main">
        <a routerLink="/" routerLinkActive="current" [routerLinkActiveOptions]="rootMatch" ariaCurrentWhenActive="page">Configuration items</a>
        <a routerLink="/jobs" routerLinkActive="current" ariaCurrentWhenActive="page">Jobs</a>
      </nav>
    </header>
    <main id="content" tabindex="-1"><router-outlet /></main>
  `,
})
export class App {
  /** The list is the current page also with a search or a filter. */
  protected readonly rootMatch: IsActiveMatchOptions = {
    paths: 'exact',
    queryParams: 'ignored',
    fragment: 'ignored',
    matrixParams: 'ignored',
  };
}
