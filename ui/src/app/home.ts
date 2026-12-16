import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { DashboardSummary, QualityOrganizationSummary, QualitySummary, SavedQuery, SearchItem, SearchPage } from './api';
import { ApiError } from './api.service';
import { Auth } from './auth';
import { DashboardsApi } from './dashboards-api';
import { errorText } from './format';
import { HomeApi } from './home-api';
import { HomeExposure, HomeFeeds, HomeServices, HomeTrend } from './home-security';
import { HomeBlock, MY_ITEMS_QUERY, OVERVIEW, PERSON_BLOCKS, QUALITY_ROWS, homeBlocks } from './home-blocks';
import { HomeAttentionBlock, HomeChangesBlock } from './home-editor';
import { HomePlatform } from './home-platform';
import { profilesOf } from './profile';
import { QualityApi } from './quality-api';
import { countText, percentText } from './quality-rule';
import { SavedQueriesApi } from './saved-queries-api';
import { SearchApi } from './search-api';
import { QUERY_PARAM, toAddress } from './search-query';
import { Empty } from './ui/empty';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { PrintLine } from './ui/print-line';
import { Section } from './ui/section';
import { Table, TableScroll } from './ui/table';
import { RunsToDo, SilentSources, TodoCounts } from './todo';

/** The starred dashboards and searches, and the items of "My items", shown on Home: the first ones. */
const SHOWN = 10;

function failure(e: unknown, what: string): string {
  return errorText(e instanceof ApiError ? e.status : null, what);
}

const LIST_STYLE = `
  .c-home-list { list-style: none; margin: 0; padding: 0; display: grid; gap: var(--space-2); max-width: 72ch; }
  .c-home-list a { font-weight: 600; }
  .c-home-list p { margin: 2px 0 0; color: var(--text-muted); }
  .c-home-more { margin: var(--space-3) 0 0; }
`;

/**
 * "Starred dashboards": the dashboards the person starred, as links; the seeded "Overview" when none is starred, with
 * the next step (star one). Its own request: an error shows here, the other blocks still show.
 */
@Component({
  selector: 'app-home-dashboards',
  imports: [RouterLink, Empty, Loading, Message],
  changeDetection: ChangeDetectionStrategy.OnPush,
  styles: LIST_STYLE,
  template: `
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (items(); as list) {
      @if (list.length > 0) {
        <ul class="c-home-list" aria-labelledby="home-dashboards">
          @for (d of list; track d.code) {
            <li>
              <a [routerLink]="['/dashboards', d.code]">{{ d.name }}</a>
              @if (d.description) {
                <p>{{ d.description }}</p>
              }
            </li>
          }
        </ul>
      }
      @if (starred()) {
        <p class="c-home-more"><a routerLink="/dashboards">All dashboards</a></p>
      } @else {
        <div appEmpty>
          <p class="c-empty__text">No dashboard is starred yet. Star a dashboard on its page to see it here.</p>
          <a routerLink="/dashboards">Open the dashboards</a>
        </div>
      }
    } @else {
      <p appLoading>Loading the dashboards…</p>
    }
  `,
})
export class HomeDashboards {
  private readonly dashboards = inject(DashboardsApi);
  protected readonly items = signal<Pick<DashboardSummary, 'code' | 'name' | 'description'>[] | null>(null);
  protected readonly starred = signal(false);
  protected readonly error = signal<string | null>(null);

  constructor() {
    void this.load();
  }

  private async load(): Promise<void> {
    try {
      const list = await this.dashboards.favourites(SHOWN);
      if (list.items.length > 0) {
        this.starred.set(true);
        this.items.set(list.items);
        return;
      }
    } catch (e) {
      this.error.set(failure(e, 'The starred dashboards'));
      return;
    }
    // None starred: the seeded "Overview", if it is still there.
    try {
      const overview = await this.dashboards.get(OVERVIEW);
      this.items.set([{ code: overview.code, name: overview.name, description: overview.description }]);
    } catch {
      this.items.set([]);
    }
  }
}

/**
 * "My items": the items where the person who signed in, or one of their teams, is the owner, the business owner, the
 * technical owner or the support team (`MY_ITEMS_QUERY`, run through the search API), as links, with their number and
 * a link to the search screen with that search. It first asks the person of the sign-in (`GET /me/person`, on Home
 * only, so the sign-in never waits on the database). When the sign-in is linked to no person of Cairn, `me` finds
 * nothing: the block says why and who can fix it, and runs no search.
 */
@Component({
  selector: 'app-home-mine',
  imports: [RouterLink, Empty, Loading, Message],
  changeDetection: ChangeDetectionStrategy.OnPush,
  styles: LIST_STYLE,
  template: `
    @if (noPerson()) {
      <div appEmpty>
        <p class="c-empty__text" id="home-no-person">Your sign-in is not linked to a person in Cairn, so no item is yours yet. Ask a Cairn administrator to add your sign-in to your person.</p>
      </div>
    } @else if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (page(); as p) {
      @if (p.total === 0) {
        <div appEmpty>
          <p class="c-empty__text">No item has you or one of your teams as owner, business owner, technical owner or support team.</p>
          <a routerLink="/">Open the configuration items</a>
        </div>
      } @else {
        <p>{{ totalText(p.total) }} where you or one of your teams is owner, business owner, technical owner or support team.</p>
        <ul class="c-home-list" aria-labelledby="home-mine">
          @for (item of p.items; track item.id) {
            <li>
              <a [routerLink]="['/cis', item.id]">{{ nameOf(item) }}</a>
            </li>
          }
        </ul>
        <p class="c-home-more"><a routerLink="/search" [queryParams]="address">All my items in the search</a></p>
      }
    } @else {
      <p appLoading>Loading your items…</p>
    }
  `,
})
export class HomeMine {
  private readonly search = inject(SearchApi);
  private readonly home = inject(HomeApi);
  protected readonly page = signal<SearchPage | null>(null);
  protected readonly error = signal<string | null>(null);
  /** Signed in, but no person of Cairn has this sign-in (`GET /me/person`): `me` finds nothing, so nothing is asked. */
  protected readonly noPerson = signal(false);
  protected readonly address = { [QUERY_PARAM]: toAddress(MY_ITEMS_QUERY) };

  constructor() {
    void this.load();
  }

  private async load(): Promise<void> {
    try {
      if ((await this.home.myPerson()) === null) {
        this.noPerson.set(true);
        return;
      }
      this.page.set(await this.search.search({ ...MY_ITEMS_QUERY, columns: ['name'] }, SHOWN, 0));
    } catch (e) {
      this.error.set(failure(e, 'Your items'));
    }
  }

  protected totalText(total: number): string {
    return total === 1 ? '1 item' : `${countText(total)} items`;
  }

  protected nameOf(item: SearchItem): string {
    const name = item.cells['name'];
    return typeof name === 'string' && name ? name : 'An item with no name';
  }
}

/** "Starred searches": the searches the person starred, as links, and the next step (star one) when there is none. */
@Component({
  selector: 'app-home-searches',
  imports: [RouterLink, Empty, Loading, Message],
  changeDetection: ChangeDetectionStrategy.OnPush,
  styles: LIST_STYLE,
  template: `
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (items(); as list) {
      @if (list.length > 0) {
        <ul class="c-home-list" aria-labelledby="home-searches">
          @for (q of list; track q.code) {
            <li>
              <a [routerLink]="['/saved-searches', q.code]">{{ q.name }}</a>
              @if (q.description) {
                <p>{{ q.description }}</p>
              }
            </li>
          }
        </ul>
        <p class="c-home-more"><a routerLink="/saved-searches">All saved searches</a></p>
      } @else {
        <div appEmpty>
          <p class="c-empty__text">No saved search is starred yet. Star a search on its page to see it here.</p>
          <a routerLink="/saved-searches">Open the saved searches</a>
        </div>
      }
    } @else {
      <p appLoading>Loading the saved searches…</p>
    }
  `,
})
export class HomeSearches {
  private readonly searches = inject(SavedQueriesApi);
  protected readonly items = signal<SavedQuery[] | null>(null);
  protected readonly error = signal<string | null>(null);

  constructor() {
    this.searches.list(true, SHOWN).then(
      (list) => this.items.set(list.items),
      (e: unknown) => this.error.set(failure(e, 'The starred searches')),
    );
  }
}

/**
 * "Data quality by organization": the organizations with the most errors at the last run, each a link to the data
 * quality of that organization, and a link to the full page.
 */
@Component({
  selector: 'app-home-quality',
  imports: [RouterLink, Empty, Loading, Message, Table, TableScroll],
  changeDetection: ChangeDetectionStrategy.OnPush,
  styles: `.c-home-more { margin: var(--space-3) 0 0; }`,
  template: `
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (summary(); as s) {
      @if (!s.day) {
        <div appEmpty>
          <p class="c-empty__text">No data quality check has run yet.</p>
          <a routerLink="/quality">Open data quality</a>
        </div>
      } @else if (rows().length === 0) {
        <div appEmpty>
          <p class="c-empty__text">No item you can see was checked at the last run.</p>
          <a routerLink="/quality">Open data quality</a>
        </div>
      } @else {
        <div appTableScroll label="Data quality by organization">
          <table appTable id="home-quality">
            <caption class="visually-hidden">The organizations with the most errors at the last data quality run</caption>
            <thead>
              <tr>
                <th scope="col">Organization</th>
                <th scope="col" class="number">Item checks</th>
                <th scope="col" class="number">Errors</th>
                <th scope="col" class="number">Percent</th>
              </tr>
            </thead>
            <tbody>
              @for (o of rows(); track o.id) {
                <tr>
                  <th scope="row">
                    @if (o.name) {
                      <a [routerLink]="['/quality']" [queryParams]="{ organization: o.id }">{{ o.name }}</a>
                    } @else {
                      An organization you cannot see
                    }
                  </th>
                  <td class="number">{{ count(o.checked) }}</td>
                  <td class="number">{{ count(o.errors) }}</td>
                  <td class="number">{{ percent(o.percent) }}</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
        <p class="c-home-more"><a routerLink="/quality">All of data quality</a></p>
      }
    } @else {
      <p appLoading>Loading data quality…</p>
    }
  `,
})
export class HomeQuality {
  private readonly quality = inject(QualityApi);
  protected readonly count = countText;
  protected readonly percent = percentText;
  protected readonly summary = signal<QualitySummary | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly rows = computed<QualityOrganizationSummary[]>(() => (this.summary()?.organizations ?? []).slice(0, QUALITY_ROWS));

  constructor() {
    this.quality.summary(null, 0).then(
      (s) => this.summary.set(s),
      (e: unknown) => this.error.set(failure(e, 'Data quality')),
    );
  }
}

/**
 * Home (UX plan step U5, section 5.1): what needs the person, as a short stack of blocks that the profile of their
 * roles chooses (`home-blocks.ts`). Each block is one question, its own request in a `@defer` block, and a link to
 * the full page; a block that fails shows its own error. Loaded on first use, like every page but the item list.
 */
@Component({
  selector: 'app-home',
  imports: [PageHeader, PrintLine, Section, HomeMine, HomeDashboards, HomeSearches, HomeQuality, HomeFeeds, HomeExposure, HomeServices, HomeTrend, HomeAttentionBlock, HomeChangesBlock, TodoCounts, RunsToDo, SilentSources, HomePlatform, Loading],
  host: { class: 'c-page--detail' },
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <p appPrintLine></p>
    <header appPageHeader heading="Home">
      @if (printable()) {
        <ng-container ngProjectAs="[pageActions]">
          <button type="button" id="print-home" (click)="print()">Print</button>
        </ng-container>
      }
    </header>
    @for (block of blocks(); track block) {
      @switch (block) {
        @case ('feeds') {
          <div id="home-feeds">
            @defer (on immediate) {
              <app-home-feeds />
            } @placeholder {
              <p appLoading>Loading the state of the feeds…</p>
            }
          </div>
        }
        @case ('exposure') {
          <section appSection id="home-exposure-section">
            <h2 id="home-exposure">Vulnerabilities</h2>
            @defer (on immediate) {
              <app-home-exposure />
            } @placeholder {
              <p appLoading>Loading the counts…</p>
            }
          </section>
        }
        @case ('services') {
          <section appSection id="home-services-section">
            <h2 id="home-services-heading">Business services at risk</h2>
            @defer (on immediate) {
              <app-home-services />
            } @placeholder {
              <p appLoading>Loading the business services at risk…</p>
            }
          </section>
        }
        @case ('trend') {
          <section appSection id="home-trend-section">
            <h2 id="home-trend">Open exposures over time</h2>
            @defer (on immediate) {
              <app-home-trend />
            } @placeholder {
              <p appLoading>Loading the open exposures over time…</p>
            }
          </section>
        }
        @case ('todo') {
          <section appSection id="home-todo-section">
            <h2 id="home-todo">To do</h2>
            @defer (on immediate) {
              <app-todo-counts />
            } @placeholder {
              <p appLoading>Loading what waits for you…</p>
            }
          </section>
        }
        @case ('runs') {
          <section appSection id="home-runs-section">
            <h2 id="home-runs">Runs that need you</h2>
            @defer (on immediate) {
              <app-runs-to-do listId="home-run-list" />
            } @placeholder {
              <p appLoading>Loading the runs that need you…</p>
            }
          </section>
        }
        @case ('silent') {
          <section appSection id="home-silent-section">
            <h2 id="home-silent">Sources with no recent successful run</h2>
            @defer (on immediate) {
              <app-silent-sources listId="home-silent-list" />
            } @placeholder {
              <p appLoading>Loading the sources…</p>
            }
          </section>
        }
        @case ('platform') {
          <section appSection id="home-platform-section">
            <h2 id="home-platform">Platform</h2>
            @defer (on immediate) {
              <app-home-platform />
            } @placeholder {
              <p appLoading>Loading the state of the platform…</p>
            }
          </section>
        }
        @case ('attention') {
          <section appSection id="home-attention-section">
            <h2 id="home-attention">Needs your action</h2>
            @defer (on immediate) {
              <app-home-attention />
            } @placeholder {
              <p appLoading>Loading what needs your action…</p>
            }
          </section>
        }
        @case ('changes') {
          <section appSection id="home-changes-section">
            <h2 id="home-changes">Recent changes to your items</h2>
            @defer (on immediate) {
              <app-home-changes />
            } @placeholder {
              <p appLoading>Loading the recent changes…</p>
            }
          </section>
        }
        @case ('mine') {
          <section appSection id="home-mine-section">
            <h2 id="home-mine">My items</h2>
            @defer (on immediate) {
              <app-home-mine />
            } @placeholder {
              <p appLoading>Loading your items…</p>
            }
          </section>
        }
        @case ('dashboards') {
          <section appSection id="home-dashboards-section">
            <h2 id="home-dashboards">Starred dashboards</h2>
            @defer (on immediate) {
              <app-home-dashboards />
            } @placeholder {
              <p appLoading>Loading the dashboards…</p>
            }
          </section>
        }
        @case ('searches') {
          <section appSection id="home-searches-section">
            <h2 id="home-searches">Starred searches</h2>
            @defer (on immediate) {
              <app-home-searches />
            } @placeholder {
              <p appLoading>Loading the saved searches…</p>
            }
          </section>
        }
        @case ('quality') {
          <section appSection id="home-quality-section">
            <h2>Data quality by organization</h2>
            @defer (on immediate) {
              <app-home-quality />
            } @placeholder {
              <p appLoading>Loading data quality…</p>
            }
          </section>
        }
      }
    }
  `,
})
export class Home {
  private readonly auth = inject(Auth);
  /** The blocks of the profile; those of "me" only for a person who signed in (with sign-in off nobody is "me"). */
  protected readonly blocks = computed<readonly HomeBlock[]>(() =>
    homeBlocks(profilesOf(this.auth.mode(), this.auth.user()?.roles)).filter((b) => !PERSON_BLOCKS.includes(b) || this.auth.mode() === 'oidc'),
  );
  /** "Print" for the Security blocks: a report of the exposure on paper (the line on top says who printed it, when). */
  protected readonly printable = computed(() => this.blocks().includes('exposure'));

  protected print(): void {
    window.print();
  }
}
