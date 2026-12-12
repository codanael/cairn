import { Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { PartyRef } from './api';
import { ApiError, ApiService, PartyQuery } from './api.service';
import { Auth } from './auth';
import { errorText } from './format';
import { mayChangeParties } from './party';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Pagination } from './ui/pagination';
import { Table, TableScroll } from './ui/table';
import { TableToolbar } from './ui/table-toolbar';

const PAGE_SIZE = 50;

interface Row {
  id: string;
  name: string;
  active: boolean;
  organization: PartyRef | null;
  /** Email of a person, number of members of a team. */
  extra: string;
}

interface Page {
  rows: Row[];
  total: number;
  limit: number;
  offset: number;
}

/** What differs between the list of teams and the list of people. */
abstract class PartyList {
  /** A getter, not a field: the constructor of this class already needs it. */
  protected abstract get what(): { title: string; none: string; extra: string; link: string; newLabel: string };
  protected abstract read(query: PartyQuery): Promise<Page>;

  protected readonly api = inject(ApiService);
  private readonly auth = inject(Auth);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);
  protected readonly canWrite = computed(() => mayChangeParties(this.auth));
  protected readonly q = signal('');
  protected readonly organization = signal('');
  protected readonly inactive = signal(false);
  protected readonly page = signal<Page | null>(null);
  protected readonly error = signal<string | null>(null);
  private latest = 0;
  private timer: ReturnType<typeof setTimeout> | undefined;

  constructor() {
    inject(DestroyRef).onDestroy(() => clearTimeout(this.timer));
    this.route.queryParamMap.pipe(takeUntilDestroyed()).subscribe((params) => {
      this.q.set(params.get('q') ?? '');
      this.organization.set(params.get('organization') ?? '');
      this.inactive.set(params.get('inactive') === '1');
      const offset = Number(params.get('offset') ?? 0);
      void this.load(Number.isInteger(offset) && offset > 0 ? offset : 0);
    });
  }

  protected onSearch(value: string): void {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => void this.go({ q: value.trim() || null, offset: null }), 250);
  }

  protected onInactive(value: boolean): void {
    void this.go({ inactive: value ? '1' : null, offset: null });
  }

  protected allOrganizations(): void {
    void this.go({ organization: null, offset: null });
  }

  private go(params: Record<string, string | null>): Promise<boolean> {
    return this.router.navigate([], { relativeTo: this.route, queryParams: params, queryParamsHandling: 'merge' });
  }

  private async load(offset: number): Promise<void> {
    const ticket = ++this.latest;
    try {
      const page = await this.read({
        q: this.q() || undefined,
        organization: this.organization() || undefined,
        include_inactive: this.inactive() || undefined,
        limit: PAGE_SIZE,
        offset,
      });
      if (ticket === this.latest) {
        this.page.set(page);
        this.error.set(null);
      }
    } catch (e) {
      if (ticket === this.latest) {
        const status = e instanceof ApiError ? e.status : null;
        this.page.set(null);
        this.error.set(status === 422 ? 'This search cannot be run. Change the search.' : errorText(status, `The list of ${this.what.title.toLowerCase()}`));
      }
    }
  }
}

const TEMPLATE = `
  <header appPageHeader [heading]="what.title">
    <ng-container ngProjectAs="[pageActions]">
      @if (canWrite()) {
        <a class="c-btn c-btn--primary" [routerLink]="what.link + '/new'" [queryParams]="organization() ? { organization: organization() } : {}">{{ what.newLabel }}</a>
      }
    </ng-container>
  </header>
  <div class="filters" role="search">
    <label>
      Name
      <input type="search" #search [value]="q()" (input)="onSearch(search.value)" placeholder="Part of a name" />
    </label>
    <label class="check">
      <input type="checkbox" #inact [checked]="inactive()" (change)="onInactive(inact.checked)" />
      Show inactive
    </label>
  </div>
  @if (organization()) {
    <p appMessage>Only one organization is shown. <button type="button" class="link" (click)="allOrganizations()">Show all organizations</button></p>
  }
  @if (error(); as message) {
    <p appMessage kind="error" role="alert">{{ message }}</p>
  } @else if (page(); as p) {
    <div appTableToolbar [density]="p.rows.length > 0">
      <p class="c-table-toolbar__count" aria-live="polite">
        @if (p.total === 0) {
          {{ what.none }}
        } @else {
          Showing {{ p.offset + 1 }}–{{ p.offset + p.rows.length }} of {{ p.total }}
        }
      </p>
    </div>
    @if (p.rows.length > 0) {
      <div appTableScroll [label]="what.title" [top]="p.offset">
        <table appTable>
          <caption class="visually-hidden">{{ what.title }}</caption>
          <thead>
            <tr>
              <th scope="col">Name</th>
              <th scope="col">Organization</th>
              <th scope="col" [class.is-num]="what.extra === 'Members'">{{ what.extra }}</th>
            </tr>
          </thead>
          <tbody>
            @for (r of p.rows; track r.id) {
              <tr>
                <th scope="row">
                  <a class="c-table__primary" [routerLink]="[what.link, r.id]">{{ r.name }}</a>
                  @if (!r.active) {
                    <span class="muted"> (inactive)</span>
                  }
                </th>
                <td>
                  @if (r.organization; as o) {
                    <a [routerLink]="['/organizations', o.id]">{{ o.name }}</a>
                  } @else {
                    —
                  }
                </td>
                <td [class.is-num]="what.extra === 'Members'">{{ r.extra }}</td>
              </tr>
            }
          </tbody>
        </table>
      </div>
    }
    @if (p.total > 0) {
      <nav appPagination class="paging" [offset]="p.offset" [limit]="p.limit" [shown]="p.rows.length" [total]="p.total"></nav>
    }
  } @else {
    <p appLoading>Loading…</p>
  }
`;

const IMPORTS = [RouterLink, Loading, Message, PageHeader, Pagination, Table, TableScroll, TableToolbar];

/** Teams, searched by name, optionally of one organization (`?organization=`). */
@Component({ selector: 'app-team-list', imports: IMPORTS, host: { class: 'c-page--list' }, template: TEMPLATE })
export class TeamList extends PartyList {
  protected get what() {
    return { title: 'Teams', none: 'No teams match.', extra: 'Members', link: '/teams', newLabel: 'New team' };
  }

  protected async read(query: PartyQuery): Promise<Page> {
    const page = await this.api.listTeams(query);
    return { ...page, rows: page.items.map((t) => ({ ...t, extra: String(t.members) })) };
  }
}

/** People, searched by name, optionally of one organization (`?organization=`). */
@Component({ selector: 'app-people-list', imports: IMPORTS, host: { class: 'c-page--list' }, template: TEMPLATE })
export class PeopleList extends PartyList {
  protected get what() {
    return { title: 'People', none: 'Nobody matches.', extra: 'Email', link: '/people', newLabel: 'New person' };
  }

  protected async read(query: PartyQuery): Promise<Page> {
    const page = await this.api.listPeople(query);
    return { ...page, rows: page.items.map((p) => ({ ...p, extra: p.email ?? '—' })) };
  }
}
