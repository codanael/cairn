import { formatDate } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, inject, input, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Feed } from './api';
import { ApiError } from './api.service';
import { FeedsApi } from './feeds-api';
import { errorText } from './format';
import { Banner } from './ui/banner';
import { Empty } from './ui/empty';
import { Message } from './ui/message';

// The line of the feeds (UX plan steps U6 and U14): the date of the data of each feed that is on, at the top of Home
// for Security, of the Vulnerabilities page, of the page of a CVE and of the Patches page. It turns into a warning
// Banner only when a feed is late or its last import failed, so the Feeds page can stay out of the daily navigation.
// One call: `GET /feeds`.

/** "2026-12-10 06:00 UTC". */
export function utcText(iso: string): string {
  return `${formatDate(iso, 'yyyy-MM-dd HH:mm', 'en-US', 'UTC')} UTC`;
}

/** A feed that is on and needs someone: no successful import for 48 hours (the daily check), or its last import failed. */
export interface FeedProblem {
  code: string;
  label: string;
  why: string;
}

/** The feeds that are on and late or in error, with why, in words. A feed that is off is never late. */
export function feedProblems(feeds: readonly Feed[]): FeedProblem[] {
  const out: FeedProblem[] = [];
  for (const f of feeds) {
    if (!f.enabled) continue;
    if (f.stale_since) {
      out.push({ code: f.code, label: f.label, why: f.last_success_at ? 'no successful import for 48 hours' : 'never imported' });
    } else if (f.last_import?.state === 'failed') {
      out.push({ code: f.code, label: f.label, why: 'the last import failed' });
    }
  }
  return out;
}

/** "Vulnerability data: OSV Maven of 2026-12-10 06:00 UTC; CISA KEV: no data yet." The feeds that are on only. */
export function feedLine(feeds: readonly Feed[]): string {
  const on = feeds.filter((f) => f.enabled);
  const parts = on.map((f) => (f.data_date ? `${f.label} of ${utcText(f.data_date)}` : `${f.label}: no data yet`));
  return `Vulnerability data: ${parts.join('; ')}.`;
}

/** "CISA KEV: no successful import for 48 hours; OSV Maven: the last import failed." */
export function problemsText(problems: readonly FeedProblem[]): string {
  return `${problems.map((p) => `${p.label}: ${p.why}`).join('; ')}.`;
}

/**
 * The line of the feeds: the date of the data of each feed that is on. When one is late or its last import failed it
 * turns into a warning Banner that names it, with the link to the Feeds page. No feed on: the next step. The ids are
 * `<prefix>-line` and `<prefix>-late`.
 *
 * `<app-feed-line prefix="vulns-feeds" />`
 */
@Component({
  selector: 'app-feed-line',
  imports: [RouterLink, Banner, Empty, Message],
  changeDetection: ChangeDetectionStrategy.OnPush,
  styles: `.c-feed-line { margin: 0 0 var(--space-4); color: var(--text-muted); } .c-page-header .c-feed-line { margin: var(--space-2) 0 0; font-size: 13px; line-height: 20px; }`,
  template: `
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (feeds(); as list) {
      @if (on() === 0) {
        <div appEmpty>
          <p class="c-empty__text">No vulnerability feed is on, so Cairn finds no vulnerability. Ask a Cairn administrator to turn a feed on.</p>
          <a routerLink="/feeds">Open the feeds</a>
        </div>
      } @else if (problems().length > 0) {
        <div appBanner kind="warning" [id]="prefix() + '-late'">
          <strong>The vulnerability data may be out of date.</strong> {{ problemText() }} The counts can miss new vulnerabilities.
          <a bannerAction routerLink="/feeds">Open the feeds</a>
        </div>
        <p class="c-feed-line" [id]="prefix() + '-line'">{{ line() }}</p>
      } @else {
        <p class="c-feed-line" [id]="prefix() + '-line'">{{ line() }}</p>
      }
    }
  `,
})
export class FeedLine {
  private readonly api = inject(FeedsApi);
  /** The start of the ids of the line and of the banner. */
  readonly prefix = input('feeds');
  protected readonly feeds = signal<Feed[] | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly on = computed(() => (this.feeds() ?? []).filter((f) => f.enabled).length);
  protected readonly problems = computed(() => feedProblems(this.feeds() ?? []));
  protected readonly problemText = computed(() => problemsText(this.problems()));
  protected readonly line = computed(() => feedLine(this.feeds() ?? []));

  constructor() {
    this.api.feeds().then(
      (list) => this.feeds.set(list),
      (e: unknown) => this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The state of the feeds')),
    );
  }
}
