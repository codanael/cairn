import { DatePipe } from '@angular/common';
import { Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Title } from '@angular/platform-browser';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { PatchItem, PatchItems, PatchPage, PatchSummary } from './api';
import { ApiError, ApiService } from './api.service';
import { feedsLine, upgradeLine, vulnerabilities } from './ci-fixes';
import { errorText } from './format';
import { OrganizationChoice, organizationChoices } from './party';
import { PatchesApi } from './patches-api';
import { OrganizationFilter } from './vulnerabilities-api';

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
  imports: [DatePipe, RouterLink],
  template: `
    <h1>Patches</h1>
    <p class="muted">Advisories of vendors that items you may read miss. Those that fix a known exploited vulnerability first, then by severity and the number of items.</p>
    <div class="filters" role="search" aria-label="Filter the patches">
      <label>
        Search
        <input type="search" #search [value]="q()" (input)="onSearch(search.value)" placeholder="Advisory id" />
      </label>
      @if (orgChoices().length > 1 || organization()) {
        <label>
          Organization
          <select #org (change)="go({ organization: org.value || null, sub: null })">
            <option value="" [selected]="!organization()">All organizations</option>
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
      <p class="actions" id="vulnerability-filter">
        <span>Only the advisories that fix <a [routerLink]="['/vulnerabilities', v]">{{ v }}</a>.</span>
        <a [routerLink]="[]" [queryParams]="{ vulnerability: null, offset: null }" queryParamsHandling="merge">Show every advisory</a>
      </p>
    }
    @if (error(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (page(); as p) {
      <p class="count" aria-live="polite">
        @if (p.total === 0) {
          No item you may read misses an advisory.
        } @else {
          Showing {{ p.offset + 1 }}–{{ p.offset + p.items.length }} of {{ p.total }}, missed by {{ p.items_missing }} item{{ p.items_missing === 1 ? '' : 's' }}
        }
      </p>
      @if (p.items.length > 0) {
        <table id="patch-list">
          <caption class="visually-hidden">Advisories items miss, most urgent first</caption>
          <thead>
            <tr>
              <th scope="col">Advisory</th>
              <th scope="col">Released</th>
              <th scope="col">Items that miss it</th>
              <th scope="col">Fixes</th>
              <th scope="col">Packages</th>
            </tr>
          </thead>
          <tbody>
            @for (a of p.items; track a.feed + a.code) {
              <tr>
                <th scope="row">
                  <a [routerLink]="['/patches', a.code]" [queryParams]="orgParams()">{{ a.code }}</a>
                  @if (a.title) {
                    <br /><span class="muted">{{ a.title }}</span>
                  }
                </th>
                <td>{{ a.released ? (a.released | date: 'yyyy-MM-dd' : 'UTC') : 'Not known' }}</td>
                <td>{{ a.items }}</td>
                <td>{{ fixes(a) }}</td>
                <td>{{ a.packages.join(', ') }}</td>
              </tr>
            }
          </tbody>
        </table>
      }
      <nav class="paging" aria-label="Pages">
        @if (p.offset > 0) {
          <a [routerLink]="[]" [queryParams]="{ offset: previous(p) || null }" queryParamsHandling="merge" rel="prev">Previous</a>
        } @else {
          <span class="disabled">Previous</span>
        }
        @if (p.offset + p.items.length < p.total) {
          <a [routerLink]="[]" [queryParams]="{ offset: p.offset + p.limit }" queryParamsHandling="merge" rel="next">Next</a>
        } @else {
          <span class="disabled">Next</span>
        }
      </nav>
      <p class="muted">{{ feeds(p.feeds) }} Vulnerabilities decided not affected or false positive are not counted.</p>
    } @else {
      <p class="message" role="status">Loading…</p>
    }
  `,
})
export class Patches {
  private readonly api = inject(PatchesApi);
  private readonly cmdb = inject(ApiService);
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
  protected readonly filterChoices = computed<OrganizationChoice[]>(() => {
    const choices = this.orgChoices();
    const current = this.organization();
    if (!current || choices.some((c) => c.id === current)) return choices;
    return [...choices, { id: current, label: 'Another organization (inactive or unknown)' }];
  });
  /** The organization filter, carried to the page of an advisory. */
  protected readonly orgParams = computed(() =>
    this.organization() ? { organization: this.organization(), sub: this.withSubs() ? null : 'no' } : {},
  );
  protected readonly fixes = patchFixesText;
  protected readonly feeds = feedsLine;
  private latest = 0;
  private timer: ReturnType<typeof setTimeout> | undefined;

  constructor() {
    inject(DestroyRef).onDestroy(() => clearTimeout(this.timer));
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

  protected previous(p: PatchPage): number {
    return Math.max(0, p.offset - p.limit);
  }

  protected onSearch(value: string): void {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => void this.go({ q: value.trim() || null }), 250);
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
  imports: [DatePipe, RouterLink],
  template: `
    <p><a routerLink="/patches" [queryParams]="backParams()">← All patches</a></p>
    <h1>{{ code() }}</h1>
    @if (error(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (data(); as d) {
      @if (d.patch.title) {
        <p>{{ d.patch.title }}</p>
      }
      <dl class="facts">
        <dt>Released</dt>
        <dd>{{ d.patch.released ? (d.patch.released | date: 'yyyy-MM-dd' : 'UTC') : 'Not known' }}</dd>
        @if (d.patch.url) {
          <dt>Advisory</dt>
          <dd><a [href]="d.patch.url" rel="noopener noreferrer" target="_blank">{{ d.patch.url }}</a></dd>
        }
      </dl>
      <h2>Vulnerabilities it fixes</h2>
      @if (d.vulnerabilities.length === 0) {
        <p class="muted">The feed names no vulnerability for it.</p>
      } @else {
        <ul id="patch-vulnerabilities">
          @for (v of d.vulnerabilities; track v.code) {
            <li>
              <a [routerLink]="['/vulnerabilities', v.code]">{{ v.code }}</a>
              {{ v.severity ? ', ' + word(v.severity) : '' }}{{ v.kev_added ? ', known exploited' : '' }}
            </li>
          }
        </ul>
      }
      <h2>Items that miss it</h2>
      @if (items().length === 0) {
        <p class="muted">No item you may read misses it.</p>
      } @else {
        <table id="patch-items">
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
                <td>{{ word(i.ci.criticality) || 'Not set' }}</td>
                <td>
                  @for (u of i.packages; track $index) {
                    <div>{{ upgradeOf(u) }}</div>
                  }
                </td>
                <td>{{ i.vulnerabilities.join(', ') }}</td>
              </tr>
            }
          </tbody>
        </table>
        @if (items().length < d.total) {
          <p class="actions">
            <button type="button" [disabled]="busy()" (click)="more()">Show more items</button>
            <span class="muted">{{ items().length }} of {{ d.total }}</span>
          </p>
        }
      }
    } @else {
      <p class="message" role="status">Loading…</p>
    }
  `,
})
export class PatchDetail {
  private readonly api = inject(PatchesApi);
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
      this.filter.set(filterOf(this.route.snapshot.queryParamMap));
      void this.load();
    });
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
