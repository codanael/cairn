import { DatePipe } from '@angular/common';
import { Component, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { Feed, FeedImport } from './api';
import { ApiError } from './api.service';
import { Author } from './author';
import { FeedsApi } from './feeds-api';
import { errorText } from './format';
import { Rights } from './rights';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Section } from './ui/section';
import { Pill } from './ui/status';
import { Table, TableScroll } from './ui/table';
import { TableToolbar } from './ui/table-toolbar';

const LIMIT = 50;

/** The state of an import in words. */
export function importStateText(i: Pick<FeedImport, 'state'>): string {
  return i.state === 'running' ? 'Running' : i.state === 'done' ? 'Done' : 'Failed';
}

/** What an import changed, in words: "2 new, 1 changed, 3 could not be read". Unchanged documents are not named. */
export function countsText(i: Pick<FeedImport, 'new' | 'changed' | 'withdrawn' | 'failed' | 'files_applied'>): string {
  const parts: string[] = [];
  if (i.new) parts.push(`${i.new} new`);
  if (i.changed) parts.push(`${i.changed} changed`);
  if (i.withdrawn) parts.push(`${i.withdrawn} withdrawn`);
  if (i.failed) parts.push(`${i.failed} could not be read`);
  if (parts.length === 0) {
    return i.files_applied === 0 ? 'Nothing new in the mirror' : 'No change';
  }
  return parts.join(', ');
}

/** "On", "Off", or "On, no successful import since …" for a feed the daily check found stale. */
export function feedStateText(f: Pick<Feed, 'enabled' | 'stale_since' | 'last_success_at'>): string {
  if (!f.enabled) {
    return 'Off';
  }
  if (f.stale_since) {
    return f.last_success_at ? 'On, no successful import for 48 hours' : 'On, never imported';
  }
  return 'On';
}

/**
 * The Feeds page (`/feeds`, ADR 0039): the vulnerability feeds that Cairn imports from the mirror, the date of their
 * data, and their last imports with what each changed and the documents that could not be read. An administrator
 * turns a feed on or off. Times are in UTC.
 */
@Component({
  selector: 'app-feeds',
  imports: [DatePipe, RouterLink, Loading, Message, PageHeader, Pill, Section, Table, TableScroll, TableToolbar],
  host: { class: 'c-page--list' },
  styles: `
    .c-feeds__name { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-1) var(--space-2); }
    .c-feeds .filters { margin: 0; }
    .c-feeds .c-table td.c-feeds__last { white-space: normal; min-width: 20ch; overflow-wrap: anywhere; }
    .c-feeds .c-table td.is-wrap { min-width: 10ch; }
    .c-feeds #feeds thead th { white-space: normal; }
  `,
  template: `
    <header appPageHeader heading="Feeds">
      <ng-container ngProjectAs="[pageMeta]">
        <span>Cairn imports the vulnerability feeds from the internal mirror. Answers about a vulnerability are as fresh as the date of the data.</span>
      </ng-container>
    </header>

    @if (notice(); as text) {
      <p appMessage kind="success" role="status">{{ text }}</p>
    }
    @if (actionError(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    }

    <div class="c-feeds">
      @if (feedsError(); as message) {
        <p appMessage kind="error" role="alert">{{ message }}</p>
      } @else if (feeds(); as list) {
        <div appTableScroll label="Vulnerability data from the mirror">
          <table appTable id="feeds">
            <caption class="visually-hidden">
              Feeds
            </caption>
            <thead>
              <tr>
                <th scope="col">Feed</th>
                <th scope="col">State</th>
                <th scope="col">Date of the data (UTC)</th>
                <th scope="col">Last import (UTC)</th>
                <th scope="col" class="is-num">Documents</th>
                @if (rights.isAdmin()) {
                  <th scope="col"><span class="visually-hidden">Actions</span></th>
                }
              </tr>
            </thead>
            <tbody>
              @for (f of list; track f.code) {
                <tr>
                  <th scope="row" class="is-wrap">
                    <span class="c-feeds__name">
                      <span class="c-table__primary">{{ f.label }}</span>
                      @if (f.last_import?.state === 'failed') {
                        <span appPill>Import failed</span>
                      } @else if (f.enabled && f.stale_since) {
                        <span appPill kind="warning">Data out of date</span>
                      }
                    </span>
                    <div class="muted">{{ f.code }}</div>
                  </th>
                  <td class="is-wrap" [class.field-error]="f.enabled && !!f.stale_since">{{ stateText(f) }}</td>
                  <td class="is-wrap">{{ f.data_date ? (f.data_date | date: 'yyyy-MM-dd HH:mm' : 'UTC') : 'No data yet' }}</td>
                  <td class="c-feeds__last">
                    @if (f.last_import; as i) {
                      <span [class.field-error]="i.state === 'failed'">{{ importState(i) }}</span>
                      {{ i.started_at | date: 'yyyy-MM-dd HH:mm' : 'UTC' }}
                      <div class="muted">{{ i.state === 'failed' && i.error ? i.error : counts(i) }}</div>
                    } @else {
                      Never
                    }
                  </td>
                  <td class="is-num">{{ f.documents }}</td>
                  @if (rights.isAdmin()) {
                    <td>
                      <button type="button" [disabled]="busy()" [attr.aria-label]="(f.enabled ? 'Turn off ' : 'Turn on ') + f.label" (click)="toggle(f)">
                        {{ f.enabled ? 'Turn off' : 'Turn on' }}
                      </button>
                    </td>
                  }
                </tr>
              }
            </tbody>
          </table>
        </div>
        <p class="muted">Imports run on a schedule (<a routerLink="/jobs" [queryParams]="{ state: 'all', kind: 'vuln.feed_import' }">Jobs</a>).</p>
      } @else {
        <p appLoading>Loading…</p>
      }

      <section appSection id="recent-imports">
        <h2>Recent imports</h2>
        <div appTableToolbar [density]="(imports()?.length ?? 0) > 0">
          <div class="filters">
            <label>
              Feed
              <select #fd (change)="filter(fd.value)">
                <option value="" [selected]="!feedFilter()">All feeds</option>
                @for (f of feeds() ?? []; track f.code) {
                  <option [value]="f.code" [selected]="f.code === feedFilter()">{{ f.label }}</option>
                }
              </select>
            </label>
          </div>
        </div>
        @if (importsError(); as message) {
          <p appMessage kind="error" role="alert">{{ message }}</p>
        } @else if (imports(); as list) {
          @if (list.length === 0) {
            <p class="count">No imports yet.</p>
          } @else {
            <div appTableScroll label="Recent imports">
              <table appTable id="imports">
                <caption class="visually-hidden">
                  Recent imports, newest first
                </caption>
                <thead>
                  <tr>
                    <th scope="col" class="is-num">Import</th>
                    <th scope="col">Feed</th>
                    <th scope="col">State</th>
                    <th scope="col">Started (UTC)</th>
                    <th scope="col">Files read</th>
                    <th scope="col" class="is-num">New</th>
                    <th scope="col" class="is-num">Changed</th>
                    <th scope="col" class="is-num">Unchanged</th>
                    <th scope="col" class="is-num">Withdrawn</th>
                    <th scope="col" class="is-num">Could not be read</th>
                  </tr>
                </thead>
                <tbody>
                  @for (i of list; track i.id) {
                    <tr>
                      <th scope="row" class="is-num">{{ i.id }}</th>
                      <td>{{ i.feed }}</td>
                      <td class="is-wrap">
                        <span [class.field-error]="i.state === 'failed'">{{ importState(i) }}</span>
                        @if (i.error) {
                          <div class="error-text">{{ i.error }}</div>
                        }
                      </td>
                      <td>{{ i.started_at | date: 'yyyy-MM-dd HH:mm:ss' : 'UTC' }}</td>
                      <td>{{ i.files_applied }} of {{ i.files_listed }}</td>
                      <td class="is-num">{{ i.new }}</td>
                      <td class="is-num">{{ i.changed }}</td>
                      <td class="is-num">{{ i.unchanged }}</td>
                      <td class="is-num">{{ i.withdrawn }}</td>
                      <td class="is-num is-wrap">
                        {{ i.failed }}
                        @if (i.problems.length > 0) {
                          <details>
                            <summary>Why</summary>
                            <ul>
                              @for (p of i.problems; track $index) {
                                <li>{{ p.key ?? 'Unnamed document' }}: {{ p.problem }}</li>
                              }
                            </ul>
                            @if (i.failed > i.problems.length) {
                              <p class="muted">Only the first {{ i.problems.length }} are kept.</p>
                            }
                          </details>
                        }
                      </td>
                    </tr>
                  }
                </tbody>
              </table>
            </div>
            @if (list.length === limit) {
              <p class="muted">Only the {{ limit }} most recent imports are shown.</p>
            }
          }
        } @else {
          <p appLoading>Loading…</p>
        }
      </section>
    </div>
  `,
})
export class Feeds {
  private readonly api = inject(FeedsApi);
  private readonly author = inject(Author);
  protected readonly rights = inject(Rights);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);

  protected readonly limit = LIMIT;
  protected readonly feeds = signal<Feed[] | null>(null);
  protected readonly feedsError = signal<string | null>(null);
  protected readonly imports = signal<FeedImport[] | null>(null);
  protected readonly importsError = signal<string | null>(null);
  protected readonly feedFilter = signal('');
  protected readonly notice = signal<string | null>(null);
  protected readonly actionError = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly stateText = feedStateText;
  protected readonly importState = importStateText;
  protected readonly counts = countsText;
  private latest = 0;

  constructor() {
    void this.loadFeeds();
    this.route.queryParamMap.pipe(takeUntilDestroyed()).subscribe((params) => {
      const feed = params.get('feed') ?? '';
      this.feedFilter.set(/^[a-z][a-z0-9-]{1,49}$/.test(feed) ? feed : '');
      void this.loadImports();
    });
  }

  protected filter(feed: string): void {
    void this.router.navigate([], { relativeTo: this.route, queryParams: { feed: feed || null }, queryParamsHandling: 'merge' });
  }

  private async loadFeeds(): Promise<void> {
    try {
      this.feeds.set(await this.api.feeds());
      this.feedsError.set(null);
    } catch (e) {
      this.feedsError.set(errorText(e instanceof ApiError ? e.status : null, 'The list of feeds'));
    }
  }

  private async loadImports(): Promise<void> {
    const ticket = ++this.latest;
    try {
      const list = await this.api.imports(this.feedFilter(), LIMIT);
      if (ticket === this.latest) {
        this.imports.set(list);
        this.importsError.set(null);
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.imports.set(null);
        this.importsError.set(errorText(e instanceof ApiError ? e.status : null, 'The list of imports'));
      }
    }
  }

  protected async toggle(f: Feed): Promise<void> {
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.notice.set(null);
    this.actionError.set(null);
    try {
      const updated = await this.api.setEnabled(f.code, !f.enabled, { actor: this.author.name() });
      this.feeds.update((list) => (list ?? []).map((x) => (x.code === updated.code ? updated : x)));
      this.notice.set(updated.enabled ? `${f.label} is on.` : `${f.label} is off. It is no longer imported.`);
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      this.actionError.set(
        status === 403
          ? 'Only an administrator can turn a feed on or off.'
          : status === null
            ? `${f.label} could not be changed: the server cannot be reached.`
            : `${f.label} could not be changed: the server answered with an error (${status}).`,
      );
    } finally {
      this.busy.set(false);
    }
  }
}
