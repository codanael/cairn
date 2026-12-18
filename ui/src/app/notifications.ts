import { DatePipe } from '@angular/common';
import { Component, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, ParamMap, Router, RouterLink } from '@angular/router';
import { Notification } from './api';
import { ApiError } from './api.service';
import { Bell } from './bell';
import { errorText } from './format';
import { InboxApi, InboxQuery } from './inbox-api';
import { itemName, mentionText, noteFragment, notificationSource, notificationText } from './notification-text';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Table, TableScroll } from './ui/table';
import { TableToolbar } from './ui/table-toolbar';

const LIMIT = 50;

export interface InboxFilters {
  /** `?unread=1`: only the unread lines. */
  unread: boolean;
  offset: number;
}

export function inboxFiltersOf(params: ParamMap): InboxFilters {
  const offset = Number(params.get('offset') ?? '0');
  return { unread: params.get('unread') === '1', offset: Number.isInteger(offset) && offset > 0 ? offset : 0 };
}

export function inboxQueryOf(f: InboxFilters): InboxQuery {
  return { limit: LIMIT, offset: f.offset, ...(f.unread ? { unread: true } : {}) };
}

/**
 * The page "Notifications" (`/notifications`, ADR 0073): the person's own lines, newest first, from the bell of the top
 * bar ("All notifications"). A list page like Events: one filter (only the unread), "Newer" and "Older", and "Mark all
 * as read". A line names the item when it is about one item, or the count of the items of a bulk change.
 */
@Component({
  selector: 'app-notifications',
  imports: [DatePipe, RouterLink, Loading, Message, PageHeader, Table, TableScroll, TableToolbar],
  host: { class: 'c-page--list' },
  styles: `
    :host .c-inbox__tools { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-4); margin-bottom: var(--space-3); }
    :host .c-inbox__pages { display: flex; gap: var(--space-4); padding: var(--space-3) 0; }
  `,
  template: `
    <header appPageHeader heading="Notifications">
      <ng-container ngProjectAs="[pageMeta]">
        <span>What the triggers, the alerts before a date and the mentions in notes told you about the items of the organizations you may read, newest first. Times are in UTC.</span>
      </ng-container>
      <ng-container ngProjectAs="[pageActions]">
        <a routerLink="/notification-settings" id="inbox-settings">Notification settings</a>
      </ng-container>
    </header>

    <div class="c-inbox__tools">
      <label class="c-check"><input type="checkbox" id="inbox-unread" [checked]="filters().unread" (change)="onlyUnread(!filters().unread)" /><span>Only the unread ones</span></label>
      @if (unread()) {
        <button type="button" id="inbox-mark-all" [disabled]="busy()" (click)="markAll()">Mark all as read</button>
      }
    </div>
    @if (done(); as message) {
      <p appMessage kind="success" role="status">{{ message }}</p>
    }
    @if (failure(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (lines(); as list) {
      <div appTableToolbar [density]="list.length > 0">
        <p class="c-table-toolbar__count" aria-live="polite">
          @if (list.length === 0) {
            {{ filters().unread ? 'No unread notification.' : 'No notification yet.' }}
          } @else {
            Notifications {{ filters().offset + 1 }}–{{ filters().offset + list.length }} · {{ unread() }} unread
          }
        </p>
      </div>
      @if (list.length > 0) {
        <div appTableScroll label="Notifications" [top]="filters().offset">
          <table appTable id="inbox">
            <caption class="visually-hidden">
              Notifications, newest first
            </caption>
            <thead>
              <tr>
                <th scope="col">Time (UTC)</th>
                <th scope="col">What happened</th>
                <th scope="col">Organization</th>
                <th scope="col">Trigger</th>
                <th scope="col">Read</th>
              </tr>
            </thead>
            <tbody>
              @for (n of list; track n.id) {
                <tr>
                  <td>{{ n.created_at | date: 'yyyy-MM-dd HH:mm' : 'UTC' }}</td>
                  <td class="is-wrap">
                    @if (n.kind === 'mention' && n.ci_id && note(n); as fragment) {
                      {{ mention(n) }}
                      <a [routerLink]="['/cis', n.ci_id]" [queryParams]="{ tab: 'activity' }" [fragment]="fragment" (click)="opened(n)">{{ name(n) ?? 'an item' }}</a>
                    } @else {
                      @if (n.ci_id && name(n); as item) {
                        <a [routerLink]="['/cis', n.ci_id]" (click)="opened(n)">{{ item }}</a>
                      }
                      {{ text(n) }}
                    }
                  </td>
                  <td>{{ n.organization.name ?? '—' }}</td>
                  <td class="is-wrap">{{ source(n) }}</td>
                  <td>
                    @if (n.read_at) {
                      Read
                    } @else {
                      <button type="button" class="link" [disabled]="busy()" (click)="markOne(n)" [attr.aria-label]="'Mark as read: ' + (name(n) ?? text(n))">Mark as read</button>
                    }
                  </td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      }
      @if (filters().offset > 0 || more()) {
        <nav class="c-inbox__pages" aria-label="Pages">
          <button type="button" [disabled]="filters().offset === 0" (click)="page(-1)">Newer</button>
          <button type="button" [disabled]="!more()" (click)="page(1)">Older</button>
        </nav>
      }
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class Notifications {
  private readonly api = inject(InboxApi);
  private readonly bell = inject(Bell);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);

  protected readonly filters = signal<InboxFilters>({ unread: false, offset: 0 });
  protected readonly lines = signal<Notification[] | null>(null);
  protected readonly unread = signal(0);
  protected readonly more = signal(false);
  protected readonly failure = signal<string | null>(null);
  protected readonly done = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly text = notificationText;
  protected readonly source = notificationSource;
  protected readonly name = itemName;
  protected readonly mention = mentionText;
  protected readonly note = noteFragment;
  private latest = 0;

  constructor() {
    this.route.queryParamMap.pipe(takeUntilDestroyed()).subscribe((params) => {
      this.filters.set(inboxFiltersOf(params));
      void this.load();
    });
  }

  protected onlyUnread(on: boolean): void {
    void this.router.navigate([], { relativeTo: this.route, queryParams: { unread: on ? 1 : null, offset: null }, queryParamsHandling: 'merge' });
  }

  protected page(step: number): void {
    const offset = Math.max(0, this.filters().offset + step * LIMIT);
    void this.router.navigate([], { relativeTo: this.route, queryParams: { offset: offset || null }, queryParamsHandling: 'merge' });
  }

  protected markAll(): Promise<void> {
    return this.mark({ all: true }, 'Every notification is read.');
  }

  protected markOne(n: Notification): Promise<void> {
    return this.mark({ ids: [n.id] }, 'The notification is read.');
  }

  /** The item of a line opens: the line is read. */
  protected opened(n: Notification): void {
    if (!n.read_at) {
      this.api
        .markRead({ ids: [n.id] })
        .then(() => this.bell.refresh())
        .catch(() => undefined);
    }
  }

  private async mark(body: { all: true } | { ids: number[] }, message: string): Promise<void> {
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.done.set(null);
    try {
      await this.api.markRead(body);
      await this.load();
      this.done.set(message);
      void this.bell.refresh();
    } catch (e) {
      this.failure.set(errorText(e instanceof ApiError ? e.status : null, 'The notifications'));
    } finally {
      this.busy.set(false);
    }
  }

  private async load(): Promise<void> {
    const ticket = ++this.latest;
    try {
      const page = await this.api.list(inboxQueryOf(this.filters()));
      if (ticket === this.latest) {
        this.lines.set(page.items);
        this.unread.set(page.unread);
        this.more.set(page.more);
        this.failure.set(null);
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.lines.set(null);
        this.failure.set(errorText(e instanceof ApiError ? e.status : null, 'The notifications'));
      }
    }
  }
}
