import { Component, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { Install, InstallPage, LicenceCount, PackagePage, PackageVersions } from './api';
import { ApiError } from './api.service';
import { errorText } from './format';
import { anyLicence, licencesText } from './licences';
import { SoftwareApi } from './software-api';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Pagination } from './ui/pagination';
import { OrgTag } from './ui/status';
import { Table, TableScroll } from './ui/table';
import { TableToolbar } from './ui/table-toolbar';
import { debounced } from './ui/later';

const PAGE_SIZE = 50;

/** "Critical", or "" when the item has none. */
export function criticalityText(value: string | null): string {
  return value ? value[0].toUpperCase() + value.slice(1) : '';
}

/** The version of an install, in words: the versions that cannot be compared are "to check", never safe. */
export function installVersionText(install: Install): string {
  const version = install.version ?? 'No version given';
  return install.to_check ? `${version} (to check)` : version;
}

/**
 * The package URL of one version of a package: `pkg:rpm/redhat/openssl?distro=rhel-9` and `1:3.0.7` give
 * `pkg:rpm/redhat/openssl@1%3A3.0.7?distro=rhel-9` (the version goes before the qualifiers, percent-encoded).
 */
export function purlWithVersion(purl: string, version: string): string {
  const cut = purl.search(/[?#]/);
  const base = cut < 0 ? purl : purl.slice(0, cut);
  const rest = cut < 0 ? '' : purl.slice(cut);
  return `${base}@${encodeURIComponent(version)}${rest}`;
}

/**
 * The worked example in the field "Below version" (UX plan step U14): "For example 2.17.0: the items with log4j-core
 * before 2.17.0". The name is the last part of the package URL.
 */
export function belowPlaceholder(purl: string): string {
  const name = purl.replace(/^pkg:[^/]+\//, '').replace(/^.*\//, '').replace(/[@?#].*$/, '') || 'this package';
  return `For example 2.17.0: the items with ${name} before 2.17.0`;
}

/** The message when the installs cannot be loaded. */
export function installsErrorText(status: number | null, below: string): string {
  if (status === 422 && below) {
    return `"${below}" cannot be read as a version of this package. Write a version such as 2.15.0.`;
  }
  if (status === 404) {
    return 'No item you may read has this package.';
  }
  return errorText(status, 'The items with this package');
}

/**
 * The Software page (`/software`, ADR 0038): the packages on the items the user may read, the versions of one
 * package, and the items that have it, optionally only those below a version ("below version"). It answers "who has
 * log4j-core below 2.15.0?" before a feed knows the vulnerability.
 */
@Component({
  selector: 'app-software',
  imports: [RouterLink, Loading, Message, OrgTag, PageHeader, Pagination, Table, TableScroll, TableToolbar],
  host: { class: 'c-page--list' },
  template: `
    @if (purl(); as p) {
      <p class="c-back"><a routerLink="/software">← All packages</a></p>
      <header appPageHeader [heading]="p">
        <ng-container ngProjectAs="[pageMeta]">
          @if (versions(); as v) {
            <span>
              On {{ v.items }} item{{ v.items === 1 ? '' : 's' }} you may read.
              @if (v.no_version_items > 0) {
                {{ v.no_version_items }} of them give no version.
              }
            </span>
          }
        </ng-container>
      </header>
      @if (versionsError(); as message) {
        <p appMessage kind="error" role="alert">{{ message }}</p>
      } @else if (versions(); as v) {
        <p id="package-licences">
          @if (v.licences?.length) {
            Licences, as the SBOMs say: {{ licences(v.licences) }}.
          } @else {
            <span class="muted">No SBOM you may read gives a licence for this package.</span>
          }
        </p>
        <div appTableScroll label="Versions">
          <table appTable id="versions">
            <caption class="c-sw-caption">Versions, lowest first; versions that cannot be compared last</caption>
            <thead>
              <tr>
                <th scope="col">Version</th>
                <th scope="col" class="is-num">Items</th>
                @if (withLicences(v.versions)) {
                  <th scope="col">Licences</th>
                }
              </tr>
            </thead>
            <tbody>
              @for (x of v.versions; track x.version) {
                <tr>
                  <td>
                    <a class="u-mono" [routerLink]="[]" [queryParams]="{ purl: p, below: null, version: x.version, offset: null }">{{ x.version }}</a>
                    @if (x.to_check) {
                      <span class="muted">(to check)</span>
                    }
                  </td>
                  <td class="is-num">{{ x.items }}</td>
                  @if (withLicences(v.versions)) {
                    <td>{{ licences(x.licences) }}</td>
                  }
                </tr>
              }
            </tbody>
          </table>
        </div>
      } @else {
        <p appLoading>Loading…</p>
      }

      <h2>Where it is</h2>
      <form class="filters" role="search" aria-label="Items below a version" (submit)="onBelow($event, bl.value)">
        <div class="field">
          <label for="sw-below">Below version</label>
          <input id="sw-below" #bl [value]="below()" [placeholder]="belowExample(p)" />
        </div>
        <button type="submit" class="c-sw-show">Show</button>
        @if (below() || version()) {
          <a class="c-sw-show" [routerLink]="[]" [queryParams]="{ purl: p, below: null, version: null, offset: null }">All versions</a>
        }
      </form>
      @if (version()) {
        <p class="muted">Only the version {{ version() }}.</p>
      }
      @if (installsError(); as message) {
        <p appMessage kind="error" role="alert">{{ message }}</p>
      } @else if (installs(); as page) {
        <div appTableToolbar [density]="page.items.length > 0">
          <p class="c-table-toolbar__count" aria-live="polite">
            @if (page.total === 0) {
              @if (page.below) {
                No item you may read has a version below {{ page.below }}.
              } @else {
                No item matches.
              }
            } @else {
              Showing {{ page.offset + 1 }}–{{ page.offset + page.items.length }} of {{ page.total }}
            }
          </p>
        </div>
        @if (page.below && page.items.length > 0) {
          <p class="muted">A version "to check" cannot be compared with {{ page.below }}: it is never counted as safe.</p>
        }
        @if (page.items.length > 0) {
          <div appTableScroll [label]="'Items that have ' + p" [top]="page.offset">
            <table appTable id="installs">
              <caption class="visually-hidden">Items that have {{ p }}</caption>
              <thead>
                <tr>
                  <th scope="col">Item</th>
                  <th scope="col">Class</th>
                  <th scope="col">Organization</th>
                  <th scope="col">Criticality</th>
                  <th scope="col">Version</th>
                  <th scope="col">Source</th>
                </tr>
              </thead>
              <tbody>
                @for (i of page.items; track $index) {
                  <tr>
                    <th scope="row">
                      <a class="c-truncate c-table__primary" [routerLink]="['/cis', i.ci.id]">{{ i.ci.name }}</a>
                    </th>
                    <td>{{ i.ci.class_label }}</td>
                    <td>
                      @if (i.ci.organization_name; as org) {
                        <span [appOrg]="org"></span>
                      } @else {
                        —
                      }
                    </td>
                    <td>{{ criticality(i.ci.criticality) }}</td>
                    <td><span class="u-mono">{{ versionText(i) }}</span></td>
                    <td>{{ i.source_label }}</td>
                  </tr>
                }
              </tbody>
            </table>
          </div>
        }
        @if (page.total > 0) {
          <nav appPagination class="paging" [offset]="page.offset" [limit]="page.limit" [shown]="page.items.length" [total]="page.total"></nav>
        }
      } @else {
        <p appLoading>Loading…</p>
      }
    } @else {
      <header appPageHeader heading="Software">
        <ng-container ngProjectAs="[pageMeta]">
          <span>The packages on the items you may read, from their software lists (SBOM uploads and sources).</span>
        </ng-container>
      </header>
      <div class="filters" role="search">
        <label>
          Package
          <input type="search" #search [value]="q()" (input)="onSearch(search.value)" placeholder="Part of a name, e.g. log4j" />
        </label>
        <label>
          Licence
          <input
            type="search"
            id="sw-licence"
            #lic
            list="sw-licences"
            [value]="licence()"
            (change)="onLicence(lic.value)"
            placeholder="An SPDX id, e.g. MIT"
          />
        </label>
        <datalist id="sw-licences">
          @for (l of knownLicences(); track l.licence) {
            <option [value]="l.licence">{{ l.packages }} package{{ l.packages === 1 ? '' : 's' }}</option>
          }
        </datalist>
      </div>
      @if (licence()) {
        <p class="muted" id="licence-filter">
          Only the packages whose SBOM components name the licence {{ licence() }}, also inside an expression such as
          "MIT OR Apache-2.0".
        </p>
      }
      @if (packagesError(); as message) {
        <p appMessage kind="error" role="alert">{{ message }}</p>
      } @else if (packages(); as page) {
        <div appTableToolbar [density]="page.items.length > 0">
          <p class="c-table-toolbar__count" aria-live="polite">
            @if (page.total === 0) {
              No package matches.
            } @else {
              Showing {{ page.offset + 1 }}–{{ page.offset + page.items.length }} of {{ page.total }}
            }
          </p>
        </div>
        @if (page.items.length > 0) {
          <div appTableScroll label="Software on your items" [top]="page.offset">
            <table appTable id="packages">
              <caption class="visually-hidden">Packages on the items you may read</caption>
              <thead>
                <tr>
                  <th scope="col">Package</th>
                  <th scope="col">Type</th>
                  <th scope="col" class="is-num">Versions</th>
                  <th scope="col" class="is-num">Items</th>
                  @if (withLicences(page.items)) {
                    <th scope="col">Licences</th>
                  }
                </tr>
              </thead>
              <tbody>
                @for (x of page.items; track x.purl) {
                  <tr>
                    <th scope="row">
                      <a class="c-truncate c-table__primary u-mono" [routerLink]="[]" [queryParams]="{ purl: x.purl, q: null, offset: null }">{{ x.purl }}</a>
                    </th>
                    <td>{{ x.ecosystem }}</td>
                    <td class="is-num">{{ x.versions }}</td>
                    <td class="is-num">{{ x.items }}</td>
                    @if (withLicences(page.items)) {
                      <td>{{ licences(x.licences) }}</td>
                    }
                  </tr>
                }
              </tbody>
            </table>
          </div>
        }
        @if (page.total > 0) {
          <nav appPagination class="paging" [offset]="page.offset" [limit]="page.limit" [shown]="page.items.length" [total]="page.total"></nav>
        }
      } @else {
        <p appLoading>Loading…</p>
      }
    }
  `,
  styles: `
    .c-sw-caption { caption-side: top; text-align: left; padding: var(--space-2) 0; font-weight: 600; color: var(--text-strong); }
    .c-sw-show { align-self: flex-end; }
  `,
})
export class Software {
  private readonly api = inject(SoftwareApi);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);

  protected readonly q = signal('');
  protected readonly licence = signal('');
  protected readonly knownLicences = signal<LicenceCount[]>([]);
  protected readonly purl = signal('');
  protected readonly belowExample = belowPlaceholder;
  protected readonly below = signal('');
  protected readonly version = signal('');
  protected readonly packages = signal<PackagePage | null>(null);
  protected readonly packagesError = signal<string | null>(null);
  protected readonly versions = signal<PackageVersions | null>(null);
  protected readonly versionsError = signal<string | null>(null);
  protected readonly installs = signal<InstallPage | null>(null);
  protected readonly installsError = signal<string | null>(null);
  protected readonly criticality = criticalityText;
  protected readonly versionText = installVersionText;
  protected readonly licences = licencesText;
  protected readonly withLicences = anyLicence;
  private licencesAsked = false;
  private latest = 0;
  private shownPurl = '';
  private readonly typing = debounced(250);

  constructor() {
    this.route.queryParamMap.pipe(takeUntilDestroyed()).subscribe((params) => {
      this.q.set(params.get('q') ?? '');
      this.licence.set((params.get('licence') ?? '').trim());
      this.purl.set((params.get('purl') ?? '').trim());
      this.below.set((params.get('below') ?? '').trim());
      this.version.set((params.get('version') ?? '').trim());
      const raw = Number(params.get('offset') ?? 0);
      const offset = Number.isInteger(raw) && raw > 0 ? raw : 0;
      void (this.purl() ? this.loadPackage(offset) : this.loadPackages(offset));
    });
  }

  protected onSearch(value: string): void {
    this.typing.run(() => void this.go({ q: value.trim() || null, offset: null }));
  }

  protected onLicence(value: string): void {
    void this.go({ licence: value.trim() || null, offset: null });
  }

  protected onBelow(event: Event, value: string): void {
    event.preventDefault();
    void this.go({ below: value.trim() || null, version: null, offset: null });
  }

  private go(params: Record<string, string | null>): Promise<boolean> {
    return this.router.navigate([], { relativeTo: this.route, queryParams: params, queryParamsHandling: 'merge' });
  }

  private async loadPackages(offset: number): Promise<void> {
    const ticket = ++this.latest;
    this.shownPurl = '';
    this.loadLicences();
    try {
      const query = { ...(this.q() ? { q: this.q() } : {}), ...(this.licence() ? { licence: this.licence() } : {}) };
      const page = await this.api.packages({ ...query, limit: PAGE_SIZE, offset });
      if (ticket === this.latest) {
        this.packages.set(page);
        this.packagesError.set(null);
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.packages.set(null);
        this.packagesError.set(errorText(e instanceof ApiError ? e.status : null, 'The list of packages'));
      }
    }
  }

  /** The licences for the filter, once: without them the filter still takes any text. */
  private loadLicences(): void {
    if (this.licencesAsked) return;
    this.licencesAsked = true;
    Promise.resolve()
      .then(() => this.api.licences())
      .then(
        (found) => this.knownLicences.set(found.items),
        () => this.knownLicences.set([]),
      );
  }

  private async loadPackage(offset: number): Promise<void> {
    const ticket = ++this.latest;
    const purl = this.purl();
    const below = this.below();
    const version = this.version();
    if (purl !== this.shownPurl) {
      this.shownPurl = purl;
      this.versions.set(null);
      this.versionsError.set(null);
      this.api.versions(purl).then(
        (v) => {
          if (this.shownPurl === purl) this.versions.set(v);
        },
        (e: unknown) => {
          if (this.shownPurl === purl) {
            const status = e instanceof ApiError ? e.status : null;
            this.versionsError.set(status === 404 ? 'No item you may read has this package.' : errorText(status, 'The versions of this package'));
          }
        },
      );
    }
    this.installs.set(null);
    try {
      // A version filter is the version in the package URL (`pkg:maven/g/a@2.14.1`): the API reads it there.
      const page = await this.api.installs(version ? purlWithVersion(purl, version) : purl, version ? '' : below, PAGE_SIZE, offset);
      if (ticket === this.latest) {
        this.installs.set(page);
        this.installsError.set(null);
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.installs.set(null);
        this.installsError.set(installsErrorText(e instanceof ApiError ? e.status : null, below));
      }
    }
  }
}
