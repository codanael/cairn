import { DatePipe } from '@angular/common';
import { Component, effect, inject, input, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { CiFixes, FixVulnerability, PackageFix, PackageUpgrade } from './api';
import { ApiError } from './api.service';
import { errorText } from './format';
import { PatchesApi } from './patches-api';

// The "Fixes" section of the item page (ADR 0047): for each package with open vulnerabilities, the upgrade that fixes
// the most of them, and the advisories of vendors the item misses. The item page loads this file on first use
// (`@defer`), so the first download does not grow.

/** "2 vulnerabilities", "1 vulnerability". */
export function vulnerabilities(n: number): string {
  return `${n} vulnerabilit${n === 1 ? 'y' : 'ies'}`;
}

/** A package URL without its type, for people: `pkg:maven/org.apache/log4j-core` gives `org.apache/log4j-core`. */
export function packageName(purl: string): string {
  return purl.replace(/^pkg:[^/]+\//, '');
}

/**
 * The recommended upgrade in words: "Upgrade to 2.17.1 fixes 4 vulnerabilities.", "Upgrade to 1.1 fixes 1 of 2
 * vulnerabilities. No fixed version is known for 1.", or "No fixed version is known for its 1 vulnerability."
 */
export function upgradeText(p: PackageFix): string {
  const total = p.vulnerabilities.length;
  if (p.upgrade_to === null) {
    return p.no_fix === total
      ? `No fixed version is known for its ${vulnerabilities(total)}.`
      : `No single version fixes its ${vulnerabilities(total)}.`;
  }
  const fixes = p.fixes === total ? vulnerabilities(total) : `${p.fixes} of ${vulnerabilities(total)}`;
  const missing = p.no_fix > 0 ? ` No fixed version is known for ${p.no_fix}.` : '';
  return `Upgrade to ${p.upgrade_to} fixes ${fixes}.${missing}`;
}

/** What follows the id of a vulnerability of a package: ", fixed in 2.15.0", ", known exploited, no fixed version known". */
export function fixDetail(v: FixVulnerability): string {
  const fix = v.fixed_version ? `fixed in ${v.fixed_version}` : 'no fixed version known';
  const check = v.to_check ? ' (to check: the version cannot be compared)' : '';
  const kev = v.kev_added ? ', known exploited' : '';
  return `${kev}, ${fix}${check}`;
}

/** What an advisory upgrades: "redhat/openssl-libs 1:3.0.1-43.el9_0 to 1:3.0.1-47.el9_1". */
export function upgradeLine(u: PackageUpgrade): string {
  return `${packageName(u.purl).replace(/\?.*$/, '')} ${u.version} to ${u.fixed_version}`;
}

/** "Data of the feeds: OSV, Maven of 2026-12-10; Red Hat CSAF VEX: no data yet". */
export function feedsLine(feeds: CiFixes['feeds']): string {
  if (feeds.length === 0) return 'No feed that gives fixed versions is on.';
  return `Data of the feeds: ${feeds.map((f) => `${f.label} of ${f.data_date ? f.data_date.slice(0, 10) : 'no date yet'}`).join('; ')}.`;
}

@Component({
  selector: 'app-ci-fixes',
  imports: [DatePipe, RouterLink],
  template: `
    <h2>Fixes</h2>
    @if (loadError(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (data(); as d) {
      @if (d.packages.length === 0) {
        <p class="muted" id="fixes-none">No package of this item has an open vulnerability.</p>
      } @else {
        <table id="fixes">
          <caption class="visually-hidden">Packages of this item with open vulnerabilities, and the upgrade that fixes them</caption>
          <thead>
            <tr>
              <th scope="col">Package</th>
              <th scope="col">Installed</th>
              <th scope="col">Upgrade</th>
              <th scope="col">Vulnerabilities</th>
            </tr>
          </thead>
          <tbody>
            @for (p of d.packages; track p.purl + ' ' + p.version) {
              <tr>
                <th scope="row">
                  <a routerLink="/software" [queryParams]="{ purl: p.purl }">{{ name(p.purl) }}</a>
                </th>
                <td>{{ p.version }}</td>
                <td>{{ upgrade(p) }}</td>
                <td>
                  @for (v of p.vulnerabilities; track v.code) {
                    <div><a [routerLink]="['/vulnerabilities', v.code]">{{ v.code }}</a>{{ detail(v) }}</div>
                  }
                </td>
              </tr>
            }
          </tbody>
        </table>
        @if (d.packages_total > d.packages.length) {
          <p class="muted">{{ d.packages.length }} of {{ d.packages_total }} packages, the most urgent first.</p>
        }
      }
      <h3>Missing patches</h3>
      @if (d.patches.length === 0) {
        <p class="muted" id="patches-none">No advisory of a vendor is known to be missing on this item.</p>
      } @else {
        <table id="missing-patches">
          <caption class="visually-hidden">Advisories of vendors this item misses</caption>
          <thead>
            <tr>
              <th scope="col">Advisory</th>
              <th scope="col">Released</th>
              <th scope="col">Fixes</th>
              <th scope="col">Upgrades</th>
            </tr>
          </thead>
          <tbody>
            @for (a of d.patches; track a.feed + a.code) {
              <tr>
                <th scope="row"><a [routerLink]="['/patches', a.code]">{{ a.code }}</a></th>
                <td>{{ a.released ? (a.released | date: 'yyyy-MM-dd' : 'UTC') : 'Not known' }}</td>
                <td>{{ a.vulnerabilities.join(', ') }}</td>
                <td>
                  @for (u of a.packages; track $index) {
                    <div>{{ upgradeOf(u) }}</div>
                  }
                </td>
              </tr>
            }
          </tbody>
        </table>
      }
      <p class="muted">{{ feeds(d.feeds) }} Vulnerabilities decided not affected or false positive are not counted.</p>
    } @else {
      <p class="message" role="status">Loading…</p>
    }
  `,
})
export class CiFixesPanel {
  private readonly api = inject(PatchesApi);

  readonly ciId = input.required<string>();

  protected readonly data = signal<CiFixes | null>(null);
  protected readonly loadError = signal<string | null>(null);
  protected readonly name = packageName;
  protected readonly upgrade = upgradeText;
  protected readonly detail = fixDetail;
  protected readonly upgradeOf = upgradeLine;
  protected readonly feeds = feedsLine;
  /** The number of the last query asked: an answer for another item is dropped. */
  private asked = 0;

  constructor() {
    effect(() => {
      const id = this.ciId();
      untracked(() => {
        this.data.set(null);
        this.loadError.set(null);
        void this.load(id);
      });
    });
  }

  private async load(id: string): Promise<void> {
    const asked = ++this.asked;
    try {
      const found = await this.api.ciFixes(id);
      if (asked !== this.asked) return;
      this.data.set(found);
    } catch (e) {
      if (asked !== this.asked) return;
      this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'The fixes of this item'));
    }
  }
}
