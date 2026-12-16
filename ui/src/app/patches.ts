import { FeedLine } from './feed-line';
import { DatePipe } from '@angular/common';
import { Component, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Title } from '@angular/platform-browser';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { PatchItem, PatchItems, PatchPage, PatchSummary } from './api';
import { ApiError, ApiService } from './api.service';
import { feedsLine, upgradeLine, vulnerabilities } from './ci-fixes';
import { errorText } from './format';
import { OrgScope, scopedFilterChoices } from './org-scope';
import { OrganizationChoice, organizationChoices } from './party';
import { PatchesApi } from './patches-api';
import { DetailLayout } from './ui/detail-layout';
import { Facts } from './ui/facts';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Pagination } from './ui/pagination';
import { Section } from './ui/section';
import { Crit } from './ui/status';
import { Table, TableScroll } from './ui/table';
import { TableToolbar } from './ui/table-toolbar';
import { OrganizationFilter, filterKey } from './vulnerabilities-api';
import { debounced } from './ui/later';

const PAGE_SIZE = 50;

/** "Critical", or "" for none. */
function word(value: string | null): string {
  return value ? value[0].toUpperCase() + value.slice(1) : '';
}

/** What an advisory fixes on the items: "3 vulnerabilities, 1 known exploited. Highest severity: High." */
export function patchFixesText(p: PatchSummary): string {
  const kev = p.known_exploited > 0 ? `, ${p.known_exploited} known exploited` : '';
  const severity = p.severity ? ` Highest severity: ${word(p.severity)}.` : '';
  return `${vulnerabilities(p.vulnerabilities)}${kev}.${severity}`;
}

/** The organization filter of the URL (`organization`, `sub=no`). */
function filterOf(params: { get(name: string): string | null }): OrganizationFilter {
  const organization = params.get('organization') ?? '';
  return organization ? { organization, subOrganizations: params.get('sub') !== 'no' } : {};
}

/**
 * The Patches page (`/patches`, ADR 0047): the advisories of vendors (RHSA) that items the user may read miss, with
 * how many items miss each. Those that fix a known exploited vulnerability first, then by severity and items.
 */
@Component({
  selector: 'app-patches',
  imports: [DatePipe, RouterLink, FeedLine, Loading, Message, PageHeader, Pagination, Table, TableScroll, TableToolbar],
  host: { class: 'c-page--list' },
  styles: `
    .c-patches .filters { margin: 0 0 var(--space-2); }
    .c-patches__title { display: block; max-width: 60ch; white-space: normal; font-weight: 400; }
    .c-patches__filter { display: flex; flex-wrap: wrap; gap: var(--space-2) var(--space-4); margin: 0 0 var(--space-2); }
    .c-patches__note { margin: var(--space-2) 0 0; }
  `,
  template: `
    <header appPageHeader heading="Patches">
      <ng-container ngProjectAs="[pageMeta]">
        <span>Advisories of vendors that items you may read miss. Those that fix a known exploited vulnerability first, then by severity and the number of items.</span>
      </ng-container>
      <app-feed-line prefix="patches-feeds" />
    </header>
    <div class="c-patches">
      <div class="filters" role="search" aria-label="Filter the patches">
        <label>
          Search
          <input type="search" #search [value]="q()" (input)="onSearch(search.value)" placeholder="Advisory id" />
        </label>
        @if (filterChoices().length > 1 || organization()) {
          <label>
            Organization
            <select #org (change)="go({ organization: org.value || null, sub: null })">
              <option value="" [selected]="!organization()">{{ orgScope.ids().length ? 'All organizations shown' : 'All organizations' }}</option>
              @for (o of filterChoices(); track o.id) {
                <option [value]="o.id" [selected]="o.id === organization()">{{ o.label }}</option>
              }
            </select>
          </label>
          @if (organization()) {
            <label class="check">
              <input type="checkbox" #sub [checked]="withSubs()" (change)="go({ sub: sub.checked ? null : 'no' })" />
              Include sub-organizations
            </label>
          }
        }
      </div>
      @if (vulnerability(); as v) {
        <p class="c-patches__filter" id="vulnerability-filter">
          <span>Only the advisories that fix <a [routerLink]="['/vulnerabilities', v]">{{ v }}</a>.</span>
          <a [routerLink]="[]" [queryParams]="{ vulnerability: null, offset: null }" queryParamsHandling="merge">Show every advisory</a>
        </p>
      }
      @if (error(); as message) {
        <p appMessage kind="error" role="alert">{{ message }}</p>
      } @else if (page(); as p) {
        <div appTableToolbar [density]="p.items.length > 0">
          <p class="c-table-toolbar__count count" aria-live="polite">
            @if (p.total === 0) {
              No item you may read misses an advisory.
            } @else {
              Showing {{ p.offset + 1 }}–{{ p.offset + p.items.length }} of {{ p.total }}, missed by {{ p.items_missing }} item{{ p.items_missing === 1 ? '' : 's' }}
            }
          </p>
        </div>
        @if (p.items.length > 0) {
          <div appTableScroll label="Advisories that items miss" [top]="p.offset">
            <table appTable id="patch-list">
              <caption class="visually-hidden">Advisories items miss, most urgent first</caption>
              <thead>
                <tr>
                  <th scope="col">Advisory</th>
                  <th scope="col">Released</th>
                  <th scope="col" class="is-num">Items that miss it</th>
                  <th scope="col">Fixes</th>
                  <th scope="col">Packages</th>
                </tr>
              </thead>
              <tbody>
                @for (a of p.items; track a.feed + a.code) {
                  <tr>
                    <th scope="row" class="is-wrap">
                      <a [routerLink]="['/patches', a.code]" [queryParams]="orgParams()">{{ a.code }}</a>
                      @if (a.title) {
                        <span class="muted c-patches__title">{{ a.title }}</span>
                      }
                    </th>
                    <td>{{ a.released ? (a.released | date: 'yyyy-MM-dd' : 'UTC') : 'Not known' }}</td>
                    <td class="is-num">{{ a.items }}</td>
                    <td class="is-wrap">{{ fixes(a) }}</td>
                    <td class="is-wrap">{{ a.packages.join(', ') }}</td>
                  </tr>
                }
              </tbody>
            </table>
          </div>
        }
        <nav appPagination [offset]="p.offset" [limit]="p.limit" [shown]="p.items.length" [total]="p.total"></nav>
        <p class="muted c-patches__note">{{ feeds(p.feeds) }} Vulnerabilities decided not affected or false positive are not counted.</p>
      } @else {
        <p appLoading>Loading…</p>
      }
    </div>
  `,
})
export class Patches {
  private readonly api = inject(PatchesApi);
  private readonly cmdb = inject(ApiService);
  /** The organization scope of the top bar (UX plan step U18): the list and its filter follow it. */
  protected readonly orgScope = inject(OrgScope);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);

  protected readonly q = signal('');
  protected readonly organization = signal('');
  protected readonly withSubs = signal(true);
  protected readonly vulnerability = signal('');
  protected readonly page = signal<PatchPage | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly orgChoices = signal<OrganizationChoice[]>([]);
  /** A filter in the URL is always shown, even when it names an organization that is not in the list. */
  protected readonly filterChoices = computed<OrganizationChoice[]>(() =>
    scopedFilterChoices(this.orgChoices(), this.orgScope.ids(), this.orgScope.sharedIds(), this.organization()),
  );
  /** The organization filter, carried to the page of an advisory. */
  protected readonly orgParams = computed(() =>
    this.organization() ? { organization: this.organization(), sub: this.withSubs() ? null : 'no' } : {},
  );
  protected readonly fixes = patchFixesText;
  protected readonly feeds = feedsLine;
  private latest = 0;
  private readonly typing = debounced(250);

  constructor() {
    void organizationChoices(this.cmdb).then((choices) => this.orgChoices.set(choices));
    this.route.queryParamMap.pipe(takeUntilDestroyed()).subscribe((params) => {
      this.q.set(params.get('q') ?? '');
      const filter = filterOf(params);
      this.organization.set(filter.organization ?? '');
      this.withSubs.set(filter.subOrganizations ?? true);
      this.vulnerability.set(params.get('vulnerability') ?? '');
      const offset = Number(params.get('offset') ?? 0);
      void this.load(Number.isInteger(offset) && offset > 0 ? offset : 0);
    });
  }

  protected onSearch(value: string): void {
    this.typing.run(() => void this.go({ q: value.trim() || null }));
  }

  /** A new filter: back to the first page. */
  protected go(params: Record<string, string | null>): Promise<boolean> {
    return this.router.navigate([], { relativeTo: this.route, queryParams: { ...params, offset: null }, queryParamsHandling: 'merge' });
  }

  private async load(offset: number): Promise<void> {
    const ticket = ++this.latest;
    try {
      const page = await this.api.patches({
        organization: this.organization() || undefined,
        subOrganizations: this.withSubs(),
        scope: this.orgScope.query(),
        vulnerability: this.vulnerability() || undefined,
        q: this.q(),
        limit: PAGE_SIZE,
        offset,
      });
      if (ticket !== this.latest) return;
      this.page.set(page);
      this.error.set(null);
    } catch (e) {
      if (ticket !== this.latest) return;
      this.page.set(null);
      this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The list of patches'));
    }
  }
}

/** The page of one advisory (`/patches/RHSA-...`): what it fixes, and the items the user may read that miss it. */
@Component({
  selector: 'app-patch-detail',
  imports: [DatePipe, RouterLink, Crit, DetailLayout, Facts, Loading, Message, PageHeader, Section, Table, TableScroll],
  host: { class: 'c-page--detail' },
  styles: `
    .c-patch__title { margin: 0 0 var(--space-4); max-width: 80ch; }
    .c-patch__more { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-3); margin: var(--space-2) 0; }
    .c-patch .c-table td.c-patch__upgrades { white-space: normal; min-width: 24ch; }
    @media print { .c-patch__more { display: none; } }
  `,
  template: `
    <p class="c-back"><a routerLink="/patches" [queryParams]="backParams()">← All patches</a></p>
    <header appPageHeader [heading]="code()">
      <ng-container ngProjectAs="[pageMeta]">
        @if (data(); as d) {
          <span>{{ d.total === 1 ? '1 item misses it' : d.total + ' items miss it' }}</span>
        }
      </ng-container>
    </header>
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (data(); as d) {
      <div class="c-patch">
        @if (d.patch.title) {
          <p class="c-patch__title">{{ d.patch.title }}</p>
        }
        <div appDetailLayout>
          <aside class="c-detail__side" aria-label="Key facts">
            <dl appFacts [stack]="true">
              <dt>Released</dt>
              <dd>{{ d.patch.released ? (d.patch.released | date: 'yyyy-MM-dd' : 'UTC') : 'Not known' }}</dd>
              @if (d.patch.url) {
                <dt>Advisory</dt>
                <dd><a [href]="d.patch.url" rel="noopener noreferrer" target="_blank">{{ d.patch.url }}</a></dd>
              }
            </dl>
          </aside>
          <div class="c-detail__main">
            <section appSection id="what-it-fixes">
              <h2>Vulnerabilities it fixes</h2>
              @if (d.vulnerabilities.length === 0) {
                <p class="muted">The feed names no vulnerability for it.</p>
              } @else {
                <ul id="patch-vulnerabilities">
                  @for (v of d.vulnerabilities; track v.code) {
                    <li>
                      <a class="u-mono" [routerLink]="['/vulnerabilities', v.code]">{{ v.code }}</a>
                      {{ v.severity ? ', ' + word(v.severity) : '' }}{{ v.kev_added ? ', known exploited' : '' }}
                    </li>
                  }
                </ul>
              }
            </section>
            <section appSection id="items">
              <h2>Items that miss it</h2>
              @if (items().length === 0) {
                <p class="muted">No item you may read misses it.</p>
              } @else {
                <div appTableScroll label="Items that miss it">
                  <table appTable id="patch-items">
                    <caption class="visually-hidden">Items that miss {{ d.patch.code }}, most critical first</caption>
                    <thead>
                      <tr>
                        <th scope="col">Item</th>
                        <th scope="col">Class</th>
                        <th scope="col">Organization</th>
                        <th scope="col">Criticality</th>
                        <th scope="col">Upgrades</th>
                        <th scope="col">Fixes</th>
                      </tr>
                    </thead>
                    <tbody>
                      @for (i of items(); track i.ci.id) {
                        <tr>
                          <th scope="row"><a [routerLink]="['/cis', i.ci.id]">{{ i.ci.name }}</a></th>
                          <td>{{ i.ci.class_label }}</td>
                          <td>{{ i.ci.organization_name ?? '—' }}</td>
                          <td><span [appCrit]="i.ci.criticality"></span></td>
                          <td class="c-patch__upgrades">
                            @for (u of i.packages; track $index) {
                              <div>{{ upgradeOf(u) }}</div>
                            }
                          </td>
                          <td class="is-wrap">{{ i.vulnerabilities.join(', ') }}</td>
                        </tr>
                      }
                    </tbody>
                  </table>
                </div>
                @if (items().length < d.total) {
                  <p class="c-patch__more">
                    <button type="button" [disabled]="busy()" (click)="more()">Show more items</button>
                    <span class="muted">{{ items().length }} of {{ d.total }}</span>
                  </p>
                }
              }
            </section>
          </div>
        </div>
      </div>
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class PatchDetail {
  private readonly api = inject(PatchesApi);
  private readonly orgScope = inject(OrgScope);
  private readonly route = inject(ActivatedRoute);
  private readonly title = inject(Title);

  protected readonly code = signal('');
  protected readonly filter = signal<OrganizationFilter>({});
  protected readonly data = signal<PatchItems | null>(null);
  protected readonly items = signal<PatchItem[]>([]);
  protected readonly error = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly backParams = computed(() => {
    const f = this.filter();
    return f.organization ? { organization: f.organization, sub: f.subOrganizations === false ? 'no' : null } : {};
  });
  protected readonly word = word;
  protected readonly upgradeOf = upgradeLine;
  private latest = 0;

  constructor() {
    this.route.paramMap.pipe(takeUntilDestroyed()).subscribe((params) => {
      this.code.set(params.get('code') ?? '');
      this.filter.set(this.filterOf(this.route.snapshot.queryParamMap));
      void this.load();
    });
    // A new scope, or Back to another organization, changes only the query: the page reads the items again.
    this.route.queryParamMap.pipe(takeUntilDestroyed()).subscribe((params) => {
      const next = this.filterOf(params);
      if (filterKey(next) !== filterKey(this.filter())) {
        this.filter.set(next);
        void this.load();
      }
    });
  }

  private filterOf(params: { get(name: string): string | null }): OrganizationFilter {
    const scope = this.orgScope.query();
    return { ...filterOf(params), ...(scope ? { scope } : {}) };
  }

  private async load(): Promise<void> {
    const code = this.code();
    const ticket = ++this.latest;
    this.data.set(null);
    this.items.set([]);
    this.error.set(null);
    if (!code) return;
    try {
      const found = await this.api.patchItems(code, this.filter(), PAGE_SIZE, 0);
      if (ticket !== this.latest) return;
      this.title.setTitle(`${found.patch.code} · Patches · Cairn`);
      this.data.set(found);
      this.items.set(found.items);
    } catch (e) {
      if (ticket !== this.latest) return;
      const status = e instanceof ApiError ? e.status : null;
      this.error.set(status === 404 ? 'No feed Cairn reads has this advisory.' : errorText(status, 'This advisory'));
    }
  }

  protected async more(): Promise<void> {
    const ticket = this.latest;
    this.busy.set(true);
    try {
      const next = await this.api.patchItems(this.code(), this.filter(), PAGE_SIZE, this.items().length);
      if (ticket !== this.latest) return;
      this.items.update((list) => [...list, ...next.items]);
    } catch (e) {
      if (ticket !== this.latest) return;
      this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The items that miss this advisory'));
    } finally {
      this.busy.set(false);
    }
  }
}
