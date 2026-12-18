import { DatePipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, inject, output, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Notification } from './api';
import { Bell } from './bell';
import { InboxApi } from './inbox-api';
import { itemName, mentionText, noteFragment, notificationSource, notificationText } from './notification-text';

/** How many lines the panel shows: the page "Notifications" has the others. */
export const PANEL_LINES = 8;

/**
 * The panel of the bell of the top bar (ADR 0073, `docs/design-screens/Topbar-menus.dc.html`), loaded in a `@defer`
 * block when it opens: the latest lines, newest first, "Mark all as read" and the link to the page "Notifications".
 * Opening the item of a line marks that line read.
 */
@Component({
  selector: 'app-bell-panel',
  imports: [DatePipe, RouterLink],
  changeDetection: ChangeDetectionStrategy.OnPush,
  styles: `
    :host { display: grid; gap: var(--space-2); }
    :host .c-bell__head { display: flex; align-items: baseline; gap: var(--space-2); }
    :host .c-bell__title { font-weight: 600; color: var(--text-strong); }
    :host .c-bell__head button { margin-left: auto; }
    :host .c-bell__list { list-style: none; margin: 0; padding: 0; max-height: 60vh; overflow-y: auto; }
    :host .c-bell__line { display: grid; grid-template-columns: var(--space-2) minmax(0, 1fr); gap: 0 var(--space-2); padding: var(--space-2) 0; border-bottom: var(--stroke-1) solid var(--border-subtle); }
    :host .c-bell__dot { width: var(--space-2); height: var(--space-2); margin-top: var(--space-2); border-radius: 50%; }
    :host .c-bell__dot[data-unread] { background: var(--accent); }
    :host .c-bell__line p { grid-column: 2; margin: 0; overflow-wrap: anywhere; }
    :host .c-bell__meta { color: var(--text-muted); font-size: 12px; }
    :host .c-bell__foot { display: flex; justify-content: space-between; padding-top: var(--space-1); }
  `,
  template: `
    <div class="c-bell__head">
      <span class="c-bell__title">Notifications</span>
      @if (unread() !== null) {
        <span class="muted">{{ unread() }} unread</span>
      }
      @if (unread()) {
        <button type="button" class="link" [disabled]="busy()" (click)="markAll()">Mark all as read</button>
      }
    </div>
    @if (failure(); as message) {
      <p class="muted">{{ message }}</p>
    } @else if (lines(); as list) {
      @if (list.length === 0) {
        <p class="muted">Nothing yet. A trigger or an alert before a date that tells you about your items, or a mention in a note, writes here.</p>
      } @else {
        <ul class="c-bell__list" aria-label="Latest notifications">
          @for (n of list; track n.id) {
            <li class="c-bell__line">
              <span class="c-bell__dot" [attr.data-unread]="n.read_at ? null : ''" aria-hidden="true"></span>
              <p>
                @if (!n.read_at) {
                  <span class="u-sr-only">Unread. </span>
                }
                @if (n.kind === 'mention' && n.ci_id && note(n); as fragment) {
                  {{ mention(n) }}
                  <a [routerLink]="['/cis', n.ci_id]" [queryParams]="{ tab: 'activity' }" [fragment]="fragment" (click)="opened(n)">{{ name(n) ?? 'an item' }}</a>.
                } @else {
                  @if (n.ci_id && name(n); as item) {
                    <a [routerLink]="['/cis', n.ci_id]" (click)="opened(n)">{{ item }}</a>
                  }
                  {{ text(n) }}.
                }
              </p>
              <p class="c-bell__meta">{{ source(n) }} · {{ n.organization.name ?? '—' }} · {{ n.created_at | date: 'yyyy-MM-dd HH:mm' : 'UTC' }} UTC</p>
            </li>
          }
        </ul>
      }
    } @else {
      <p class="muted">Loading…</p>
    }
    <div class="c-bell__foot">
      <a routerLink="/notifications" (click)="done.emit()">All notifications</a>
      <a routerLink="/notification-settings" (click)="done.emit()">Settings</a>
    </div>
  `,
})
export class BellPanel {
  /** A link was followed: the panel may close. */
  readonly done = output();
  private readonly api = inject(InboxApi);
  private readonly bell = inject(Bell);
  protected readonly lines = signal<Notification[] | null>(null);
  protected readonly unread = signal<number | null>(null);
  protected readonly failure = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly text = notificationText;
  protected readonly source = notificationSource;
  protected readonly name = itemName;
  protected readonly mention = mentionText;
  protected readonly note = noteFragment;

  constructor() {
    void this.load();
  }

  protected async markAll(): Promise<void> {
    this.busy.set(true);
    try {
      await this.api.markRead({ all: true });
      await this.load();
      void this.bell.refresh();
    } catch {
      this.failure.set('The notifications could not be marked read. Try again.');
    } finally {
      this.busy.set(false);
    }
  }

  /** The item of a line opens: the line is read. */
  protected opened(n: Notification): void {
    this.done.emit();
    if (!n.read_at) {
      this.api
        .markRead({ ids: [n.id] })
        .then(() => this.bell.refresh())
        .catch(() => undefined);
    }
  }

  private async load(): Promise<void> {
    try {
      const page = await this.api.list({ limit: PANEL_LINES });
      this.lines.set(page.items);
      this.unread.set(page.unread);
      this.failure.set(null);
    } catch {
      this.failure.set('The notifications cannot be read now.');
    }
  }
}
