import { Component, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { DashboardSummary } from './api';
import { DashboardsApi } from './dashboards-api';

/** The most starred dashboards shown under the search box of the item list. */
const SHOWN = 10;

/**
 * "My dashboards": the dashboards the user starred, as links, under the search box of the item list, next to "My
 * searches". The item list loads it after itself (`@defer`), so neither its code nor its call delay the list. Nothing
 * shows without a star.
 */
@Component({
  selector: 'app-my-dashboards',
  imports: [RouterLink],
  styles: `
    nav { display: flex; flex-wrap: wrap; gap: 0.25rem 1rem; margin: 0.25rem 0 0.75rem; align-items: baseline; }
    h2 { font-size: 1rem; margin: 0; }
    ul { display: contents; list-style: none; }
  `,
  template: `
    @if (items().length > 0) {
      <nav aria-labelledby="my-dashboards">
        <h2 id="my-dashboards">My dashboards</h2>
        <ul>
          @for (d of items(); track d.code) {
            <li><a [routerLink]="['/dashboards', d.code]">{{ d.name }}</a></li>
          }
        </ul>
        @if (more()) {
          <a routerLink="/dashboards">All dashboards</a>
        }
      </nav>
    }
  `,
})
export class MyDashboards {
  protected readonly items = signal<DashboardSummary[]>([]);
  protected readonly more = signal(false);

  constructor() {
    inject(DashboardsApi)
      .favourites(SHOWN)
      .then(
        (list) => {
          this.items.set(list.items);
          this.more.set(list.total > list.items.length);
        },
        () => undefined,
      );
  }
}
