import { Component, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { Install, InstallPage, PackagePage, PackageVersions } from './api';
import { ApiError } from './api.service';
import { errorText } from './format';
import { SoftwareApi } from './software-api';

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
  imports: [RouterLink],
  template: `
    @if (purl(); as p) {
      <p><a routerLink="/software">← All packages</a></p>
      <h1>{{ p }}</h1>
      @if (versionsError(); as message) {
        <p class="message error" role="alert">{{ message }}</p>
      } @else if (versions(); as v) {
        <p>
          On {{ v.items }} item{{ v.items === 1 ? '' : 's' }} you may read.
          @if (v.no_version_items > 0) {
            {{ v.no_version_items }} of them give no version.
          }
        </p>
        <table id="versions">
          <caption>Versions, lowest first; versions that cannot be compared last</caption>
          <thead>
            <tr>
              <th scope="col">Version</th>
              <th scope="col">Items</th>
            </tr>
          </thead>
          <tbody>
            @for (x of v.versions; track x.version) {
              <tr>
                <td>
                  <a [routerLink]="[]" [queryParams]="{ purl: p, below: null, version: x.version, offset: null }">{{ x.version }}</a>
                  @if (x.to_check) {
                    <span class="muted">(to check)</span>
                  }
                </td>
                <td>{{ x.items }}</td>
              </tr>
            }
          </tbody>
        </table>
      } @else {
        <p class="message" role="status">Loading…</p>
      }

      <h2>Where it is</h2>
      <form class="filters" role="search" aria-label="Items below a version" (submit)="onBelow($event, bl.value)">
        <div class="field">
          <label for="sw-below">Below version</label>
          <input id="sw-below" #bl [value]="below()" placeholder="e.g. 2.15.0" />
        </div>
        <button type="submit">Show</button>
        @if (below() || version()) {
          <a [routerLink]="[]" [queryParams]="{ purl: p, below: null, version: null, offset: null }">All versions</a>
        }
      </form>
      @if (version()) {
        <p class="muted">Only the version {{ version() }}.</p>
      }
      @if (installsError(); as message) {
        <p class="message error" role="alert">{{ message }}</p>
      } @else if (installs(); as page) {
        <p class="count" aria-live="polite">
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
        @if (page.below && page.items.length > 0) {
          <p class="muted">A version "to check" cannot be compared with {{ page.below }}: it is never counted as safe.</p>
        }
        @if (page.items.length > 0) {
          <table id="installs">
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
                    <a [routerLink]="['/cis', i.ci.id]">{{ i.ci.name }}</a>
                  </th>
                  <td>{{ i.ci.class_label }}</td>
                  <td>{{ i.ci.organization_name ?? '—' }}</td>
                  <td>{{ criticality(i.ci.criticality) }}</td>
                  <td>{{ versionText(i) }}</td>
                  <td>{{ i.source_label }}</td>
                </tr>
              }
            </tbody>
          </table>
        }
        <nav class="paging" aria-label="Pages">
          @if (page.offset > 0) {
            <a [routerLink]="[]" [queryParams]="{ offset: previous(page) }" queryParamsHandling="merge" rel="prev">Previous</a>
          } @else {
            <span class="disabled">Previous</span>
          }
          @if (page.offset + page.items.length < page.total) {
            <a [routerLink]="[]" [queryParams]="{ offset: page.offset + page.limit }" queryParamsHandling="merge" rel="next">Next</a>
          } @else {
            <span class="disabled">Next</span>
          }
        </nav>
      } @else {
        <p class="message" role="status">Loading…</p>
      }
    } @else {
      <h1>Software</h1>
      <p class="muted">The packages on the items you may read, from their software lists (SBOM uploads and sources).</p>
      <div class="filters" role="search">
        <label>
          Package
          <input type="search" #search [value]="q()" (input)="onSearch(search.value)" placeholder="Part of a name, e.g. log4j" />
        </label>
      </div>
      @if (packagesError(); as message) {
        <p class="message error" role="alert">{{ message }}</p>
      } @else if (packages(); as page) {
        <p class="count" aria-live="polite">
          @if (page.total === 0) {
            No package matches.
          } @else {
            Showing {{ page.offset + 1 }}–{{ page.offset + page.items.length }} of {{ page.total }}
          }
        </p>
        @if (page.items.length > 0) {
          <table id="packages">
            <caption class="visually-hidden">Packages on the items you may read</caption>
            <thead>
              <tr>
                <th scope="col">Package</th>
                <th scope="col">Type</th>
                <th scope="col">Versions</th>
                <th scope="col">Items</th>
              </tr>
            </thead>
            <tbody>
              @for (x of page.items; track x.purl) {
                <tr>
                  <th scope="row">
                    <a [routerLink]="[]" [queryParams]="{ purl: x.purl, q: null, offset: null }">{{ x.purl }}</a>
                  </th>
                  <td>{{ x.ecosystem }}</td>
                  <td>{{ x.versions }}</td>
                  <td>{{ x.items }}</td>
                </tr>
              }
            </tbody>
          </table>
        }
        <nav class="paging" aria-label="Pages">
          @if (page.offset > 0) {
            <a [routerLink]="[]" [queryParams]="{ offset: previous(page) }" queryParamsHandling="merge" rel="prev">Previous</a>
          } @else {
            <span class="disabled">Previous</span>
          }
          @if (page.offset + page.items.length < page.total) {
            <a [routerLink]="[]" [queryParams]="{ offset: page.offset + page.limit }" queryParamsHandling="merge" rel="next">Next</a>
          } @else {
            <span class="disabled">Next</span>
          }
        </nav>
      } @else {
        <p class="message" role="status">Loading…</p>
      }
    }
  `,
})
export class Software {
  private readonly api = inject(SoftwareApi);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);

  protected readonly q = signal('');
  protected readonly purl = signal('');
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
  private latest = 0;
  private shownPurl = '';
  private timer: ReturnType<typeof setTimeout> | undefined;

  constructor() {
    inject(DestroyRef).onDestroy(() => clearTimeout(this.timer));
    this.route.queryParamMap.pipe(takeUntilDestroyed()).subscribe((params) => {
      this.q.set(params.get('q') ?? '');
      this.purl.set((params.get('purl') ?? '').trim());
      this.below.set((params.get('below') ?? '').trim());
      this.version.set((params.get('version') ?? '').trim());
      const raw = Number(params.get('offset') ?? 0);
      const offset = Number.isInteger(raw) && raw > 0 ? raw : 0;
      void (this.purl() ? this.loadPackage(offset) : this.loadPackages(offset));
    });
  }

  protected previous(p: { offset: number; limit: number }): number {
    return Math.max(0, p.offset - p.limit);
  }

  protected onSearch(value: string): void {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => void this.go({ q: value.trim() || null, offset: null }), 250);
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
    try {
      const page = await this.api.packages({ ...(this.q() ? { q: this.q() } : {}), limit: PAGE_SIZE, offset });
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
