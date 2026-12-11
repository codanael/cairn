import { DatePipe } from '@angular/common';
import { Component, effect, inject, input, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { CiVulnerabilities, Exposure, ExposureReason, FeedDate, VulnerabilityInfo } from './api';
import { ApiError } from './api.service';
import { LESS_EXACT, errorText } from './format';
import { ExposureState, VulnerabilitiesApi } from './vulnerabilities-api';

// The "Vulnerabilities" section of the item page (ADR 0042): the vulnerabilities the software of the item has, and
// with "Include what it depends on" those of the items it depends on. The item page loads this file on first use
// (`@defer`), so the first download does not grow.

const PAGE = 50;

const CLOSE_REASONS: Record<NonNullable<Exposure['close_reason']>, string> = {
  fixed: 'the version changed',
  removed: 'the software was removed',
  item_gone: 'the item is retired or deleted',
  feed: 'the feed changed',
  list_gone: 'no software list is left',
};

/** "Critical, 9.8", "High", "9.8", or "Not given". */
export function severityText(v: VulnerabilityInfo): string {
  const word = v.severity ? v.severity[0].toUpperCase() + v.severity.slice(1) : '';
  const score = v.cvss_score === null ? '' : v.cvss_score.toFixed(1);
  return [word, score].filter((s) => s).join(', ') || 'Not given';
}

/** "Since 2021-12-10", or "" when the vulnerability is not in the CISA list of known exploited ones. */
export function kevText(v: VulnerabilityInfo): string {
  return v.kev_added ? `Since ${v.kev_added}` : '';
}

/** The EPSS score as a percentage: "97.5 %", or "" when not known. */
export function epssText(v: VulnerabilityInfo): string {
  if (v.epss_score === null) return '';
  const pct = v.epss_score * 100;
  return `${pct >= 10 ? pct.toFixed(0) : pct.toFixed(1)} %`;
}

/** One reason, in words: "log4j-core 2.14.1, fixed in 2.15.0", "log4j-core, no version given (to check)". */
export function reasonText(r: ExposureReason): string {
  const name = r.purl.replace(/^pkg:[^/]+\//, '');
  const version = r.version === null ? 'no version given' : r.version;
  const what = `${name} ${version}`;
  const text =
    r.result === 'to_check'
      ? `${what} (to check: the version cannot be compared)`
      : r.fixed_version
        ? `${what}, fixed in ${r.fixed_version}`
        : `${what}, no fixed version known`;
  return r.exact ? text : `${text} (${LESS_EXACT})`;
}

/** The state of an exposure in words. */
export function stateText(e: Exposure): string {
  if (e.closed_at === null) {
    return e.to_check ? 'To check' : 'Open';
  }
  return `Closed: ${e.close_reason ? CLOSE_REASONS[e.close_reason] : 'no reason given'}`;
}

/** "OSV, Maven: data of 2026-12-10", for each feed; "no data yet" when a feed never imported. */
export function feedsText(feeds: FeedDate[]): string {
  return feeds.map((f) => `${f.label}: ${f.data_date ? `data of ${f.data_date.slice(0, 10)}` : 'no data yet'}`).join('; ');
}

/** "2 open, 1 to check", "No open vulnerability". */
export function countsText(d: CiVulnerabilities): string {
  if (d.open === 0) return 'No open vulnerability.';
  const open = `${d.open} open`;
  return d.to_check > 0 ? `${open}, ${d.to_check} to check.` : `${open}.`;
}

@Component({
  selector: 'app-ci-vulnerabilities',
  imports: [DatePipe, RouterLink],
  template: `
    <h2>Vulnerabilities</h2>
    <form class="inline" aria-label="Which vulnerabilities" (submit)="$event.preventDefault()">
      <label for="vu-state">Show</label>
      <select id="vu-state" [value]="state()" (change)="setState($any($event.target).value)">
        <option value="open">Open</option>
        <option value="closed">Closed</option>
        <option value="all">All</option>
      </select>
      <label>
        <input id="vu-deps" type="checkbox" [checked]="dependencies()" (change)="setDependencies($any($event.target).checked)" />
        Include what it depends on
      </label>
    </form>
    @if (loadError(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (data(); as d) {
      <p id="vulnerability-counts">{{ counts(d) }}</p>
      @if (d.hidden_dependencies > 0) {
        <p class="muted">
          {{ d.hidden_dependencies }} item{{ d.hidden_dependencies === 1 ? '' : 's' }} it depends on belong to organizations you may not read.
        </p>
      }
      @if (items().length === 0) {
        <p class="muted">No vulnerability to show.</p>
      } @else {
        <table id="vulnerabilities">
          <caption class="visually-hidden">Vulnerabilities of this item</caption>
          <thead>
            <tr>
              <th scope="col">Vulnerability</th>
              <th scope="col">Severity</th>
              <th scope="col">Known exploited</th>
              <th scope="col">EPSS</th>
              @if (d.dependencies) {
                <th scope="col">Item</th>
              }
              <th scope="col">Why</th>
              <th scope="col">State</th>
            </tr>
          </thead>
          <tbody>
            @for (e of items(); track e.id) {
              <tr>
                <td>
                  {{ e.vulnerability.code }}
                  @if (e.vulnerability.summary) {
                    <br /><span class="muted">{{ e.vulnerability.summary }}</span>
                  }
                </td>
                <td>{{ severity(e.vulnerability) }}</td>
                <td>{{ kev(e.vulnerability) }}</td>
                <td>{{ epss(e.vulnerability) }}</td>
                @if (d.dependencies) {
                  <td>
                    @if (e.depth === 0) {
                      This item
                    } @else {
                      <a [routerLink]="['/cis', e.ci.id]">{{ e.ci.name }}</a>
                    }
                  </td>
                }
                <td>
                  @for (r of e.reasons; track $index) {
                    <div>{{ reason(r) }}</div>
                  }
                </td>
                <td>
                  {{ stateOf(e) }}
                  <br /><span class="muted">
                    @if (e.closed_at) {
                      {{ e.opened_at | date: 'yyyy-MM-dd' : 'UTC' }} to {{ e.closed_at | date: 'yyyy-MM-dd' : 'UTC' }}
                    } @else {
                      Since {{ e.opened_at | date: 'yyyy-MM-dd' : 'UTC' }}
                    }
                  </span>
                </td>
              </tr>
            }
          </tbody>
        </table>
        @if (items().length < d.total) {
          <p class="actions">
            <button type="button" [disabled]="busy()" (click)="more()">Show more vulnerabilities</button>
            <span class="muted">{{ items().length }} of {{ d.total }}</span>
          </p>
        }
      }
      <p class="muted">{{ feeds(d.feeds) }}</p>
    } @else {
      <p class="message" role="status">Loading…</p>
    }
  `,
})
export class CiVulnerabilitiesPanel {
  private readonly api = inject(VulnerabilitiesApi);

  readonly ciId = input.required<string>();

  protected readonly data = signal<CiVulnerabilities | null>(null);
  protected readonly items = signal<Exposure[]>([]);
  protected readonly state = signal<ExposureState>('open');
  protected readonly dependencies = signal(false);
  protected readonly loadError = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly severity = severityText;
  protected readonly kev = kevText;
  protected readonly epss = epssText;
  protected readonly reason = reasonText;
  protected readonly stateOf = stateText;
  protected readonly feeds = feedsText;
  protected readonly counts = countsText;
  /** The number of the last query asked: an answer to an older query (another item, filter or page) is dropped. */
  private asked = 0;

  constructor() {
    effect(() => {
      const id = this.ciId();
      untracked(() => {
        // Another item: nothing of the item before stays on the screen.
        this.data.set(null);
        this.items.set([]);
        void this.load(id);
      });
    });
  }

  private async load(id: string): Promise<void> {
    const asked = ++this.asked;
    try {
      const found = await this.api.ciVulnerabilities(id, { dependencies: this.dependencies(), state: this.state(), limit: PAGE });
      if (asked !== this.asked) return;
      this.data.set(found);
      this.items.set(found.items);
      this.loadError.set(null);
    } catch (e) {
      if (asked !== this.asked) return;
      this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'The vulnerabilities of this item'));
    }
  }

  protected setState(value: string): void {
    this.state.set(value === 'closed' || value === 'all' ? value : 'open');
    void this.load(this.ciId());
  }

  protected setDependencies(value: boolean): void {
    this.dependencies.set(value);
    void this.load(this.ciId());
  }

  protected async more(): Promise<void> {
    const asked = this.asked;
    this.busy.set(true);
    try {
      const next = await this.api.ciVulnerabilities(this.ciId(), {
        dependencies: this.dependencies(),
        state: this.state(),
        limit: PAGE,
        offset: this.items().length,
      });
      if (asked !== this.asked) return;
      this.items.update((list) => [...list, ...next.items]);
    } catch (e) {
      if (asked !== this.asked) return;
      this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'The vulnerabilities of this item'));
    } finally {
      this.busy.set(false);
    }
  }
}
