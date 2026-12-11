import { Component, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { SavedQuery } from './api';
import { SavedQueriesApi } from './saved-queries-api';

/** The most starred searches shown under the search box of the item list. */
const SHOWN = 10;

/**
 * "My searches": the saved searches the user starred, as links, under the search box of the item list. The item list
 * loads it after itself (`@defer`), so neither its code nor its call delay the list. Nothing shows without a star.
 */
@Component({
  selector: 'app-my-searches',
  imports: [RouterLink],
  styles: `
    nav { display: flex; flex-wrap: wrap; gap: 0.25rem 1rem; margin: 0.25rem 0 0.75rem; align-items: baseline; }
    h2 { font-size: 1rem; margin: 0; }
    ul { display: contents; list-style: none; }
  `,
  template: `
    @if (items().length > 0) {
      <nav aria-labelledby="my-searches">
        <h2 id="my-searches">My searches</h2>
        <ul>
          @for (q of items(); track q.code) {
            <li><a [routerLink]="['/saved-searches', q.code]">{{ q.name }}</a></li>
          }
        </ul>
        @if (more()) {
          <a routerLink="/saved-searches">All saved searches</a>
        }
      </nav>
    }
  `,
})
export class MySearches {
  protected readonly items = signal<SavedQuery[]>([]);
  protected readonly more = signal(false);

  constructor() {
    inject(SavedQueriesApi)
      .list(true, SHOWN)
      .then(
        (list) => {
          this.items.set(list.items);
          this.more.set(list.total > list.items.length);
        },
        () => undefined,
      );
  }
}
