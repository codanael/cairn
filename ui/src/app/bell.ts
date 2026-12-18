import { DOCUMENT } from '@angular/common';
import { DestroyRef, Injectable, InjectionToken, effect, inject, signal, untracked } from '@angular/core';
import { UnreadCount } from './api';
import { unwrap } from './api.service';
import { unreadNotifications } from './api/sdk/unreadNotifications.gen';
import { Auth } from './auth';
import { every } from './ui/later';

/** The bell asks the count of unread notifications this often (phase 7 design, section 2.6). */
export const BELL_MS = 60_000;

/** How the bell asks the count (`GET /notifications/unread-count`); unit tests give their own. */
export const UNREAD_COUNT = new InjectionToken<() => Promise<UnreadCount>>('UNREAD_COUNT', {
  providedIn: 'root',
  factory: () => () => unwrap(() => unreadNotifications()),
});

/**
 * The count of the bell of the top bar (ADR 0073). Only for a person who signed in (sign-in on) and is a person of
 * Cairn (`person` in the answer): with sign-in off, or for a sign-in no person has, `unread` stays null and there is no
 * bell. Asked at once, then once a minute while the tab shows; not while it is hidden. Made by the bell of the top bar
 * (`bell-button.ts`), which loads when the page is idle: none of it is in the first download.
 */
@Injectable({ providedIn: 'root' })
export class Bell {
  private readonly auth = inject(Auth);
  private readonly doc = inject(DOCUMENT);
  private readonly ask = inject(UNREAD_COUNT);
  /** The count of unread lines; null: no bell. */
  readonly unread = signal<number | null>(null);
  /** Stops the asking; null while the bell does not ask. */
  private watching: (() => void) | null = null;
  private readonly onShow = () => this.shown();

  constructor() {
    effect(() => {
      const signedIn = this.auth.mode() === 'oidc' && this.auth.user() !== null;
      untracked(() => (signedIn ? this.watch() : this.stop()));
    });
    inject(DestroyRef).onDestroy(() => this.stop());
  }

  /** Asks the count now (after lines were marked read). A failed call keeps the count it had. */
  async refresh(): Promise<void> {
    try {
      const answer = await this.ask();
      if (!this.watching) {
        return; // signed out meanwhile
      }
      if (!answer.person) {
        this.stop(); // no person of Cairn has this sign-in: no bell, and nothing to ask again
        return;
      }
      this.unread.set(answer.unread);
    } catch {
      // the server cannot be reached now: the next minute asks again
    }
  }

  private watch(): void {
    if (this.watching) {
      return;
    }
    this.doc.addEventListener('visibilitychange', this.onShow);
    this.watching = () => this.doc.removeEventListener('visibilitychange', this.onShow);
    this.shown();
  }

  /** The tab shows: ask now, then once a minute; it is hidden: stop asking until it shows again. */
  private timer: (() => void) | null = null;

  private shown(): void {
    this.timer?.();
    this.timer = null;
    if (this.doc.visibilityState !== 'hidden') {
      void this.refresh();
      this.timer = every(BELL_MS, () => void this.refresh());
    }
  }

  private stop(): void {
    this.timer?.();
    this.timer = null;
    this.watching?.();
    this.watching = null;
    this.unread.set(null);
  }
}
