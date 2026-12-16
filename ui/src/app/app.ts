import { Component, DestroyRef, ElementRef, computed, effect, inject, signal, viewChild } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Title } from '@angular/platform-browser';
import {
  Event,
  NavigationCancel,
  NavigationCancellationCode,
  NavigationEnd,
  NavigationError,
  NavigationSkipped,
  RouteConfigLoadStart,
  Router,
  RouterOutlet,
} from '@angular/router';
import { Auth } from './auth';
import { statusTitle } from './title';
import { SideNav } from './ui/side-nav';
import { Prefs, THEME_CHOICE, themeAttribute } from './ui/prefs';
import { TopBar } from './ui/top-bar';
import { whenDrawn } from './ui/later';

@Component({
  selector: 'app-root',
  imports: [RouterOutlet, SideNav, TopBar],
  host: { '(document:keydown.escape)': 'closeOverlay()' },
  template: `
    <a class="c-skip-link" href="#content" (click)="skip($event)">Skip to the content</a>
    <div class="c-shell" [class.c-shell--bare]="!hasNav()" [attr.data-nav]="navState()">
      @if (hasNav()) {
        <nav appSideNav id="c-sidenav" class="c-sidenav" aria-label="Main" [url]="url()" (focusout)="leaveOverlay($event)"></nav>
        @if (narrow() && overlayOpen()) {
          <div class="c-shell__backdrop" aria-hidden="true" (click)="closeOverlay()"></div>
        }
      }
      <header appTopBar class="top c-topbar" [nav]="hasNav()" [narrow]="narrow()" [navExpanded]="navExpanded()" (navToggle)="toggleNav()"></header>
      <main id="content" class="c-main" tabindex="-1">
        @switch (auth.status()) {
          @case ('ready') {
            @if (loading()) {
              <p class="message" role="status">Loading the page…</p>
            }
            <div #page class="c-main__page">
              <router-outlet />
            </div>
          }
          @case ('no-role') {
            <div class="c-signin">
              <h1>You have no role in Cairn</h1>
              <p>You are signed in, but your account has no role in Cairn, so you cannot see its data. Ask a Cairn administrator to give you a role.</p>
            </div>
          }
          @case ('signed-out') {
            <div class="c-signin">
              <h1>You are signed out</h1>
              <p class="muted">On a shared computer, close the browser too.</p>
              <p><button type="button" class="primary" (click)="auth.signInAgain()">Sign in</button></p>
            </div>
          }
          @case ('error') {
            <div class="c-signin">
              <h1>Sign-in</h1>
              <p class="message error" role="alert">{{ auth.error() }}</p>
              <p><button type="button" class="primary" (click)="auth.signInAgain()">Sign in again</button></p>
            </div>
          }
          @default {
            <div class="c-signin">
              <p class="c-loading" role="status"><span class="c-spinner" aria-hidden="true"></span>Signing in…</p>
            </div>
          }
        }
      </main>
    </div>
  `,
})
export class App {
  protected readonly auth = inject(Auth);
  /** The navigation shows only to people who may see Cairn's pages. */
  protected readonly hasNav = computed(() => this.auth.status() === 'ready');
  /** The URL of the page shown, for the current link of the navigation. */
  protected readonly url = signal('/');
  /** A window below 1024 px: the navigation is an overlay, opened by the button of the top bar. */
  protected readonly narrow = signal(false);
  /** The overlay of a narrow window is open. */
  protected readonly overlayOpen = signal(false);
  /** The person hid the navigation of a wide window (until the page is reloaded). */
  protected readonly navHidden = signal(false);
  protected readonly navExpanded = computed(() => (this.narrow() ? this.overlayOpen() : !this.navHidden()));
  protected readonly navState = computed(() => {
    if (!this.hasNav()) {
      return null;
    }
    if (this.narrow()) {
      return this.overlayOpen() ? 'open' : null;
    }
    return this.navHidden() ? 'hidden' : null;
  });
  /** A page that loads on first use is being downloaded (ADR 0023). */
  protected readonly loading = signal(false);
  private readonly page = viewChild<ElementRef<HTMLElement>>('page');
  private readonly topBar = viewChild(TopBar);
  private readonly sideNav = viewChild<SideNav, ElementRef<HTMLElement>>(SideNav, { read: ElementRef });
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);

  constructor() {
    // The sign-in pages are not routes of their own: give them a title. Routes set theirs (see CairnTitleStrategy).
    const title = inject(Title);
    effect(() => {
      const own = statusTitle(this.auth.status());
      if (own) {
        title.setTitle(own);
      }
    });
    const router = inject(Router);
    this.url.set(router.url);
    router.events.pipe(takeUntilDestroyed()).subscribe((e) => this.follow(e));
    this.followTheme();
    if (typeof matchMedia === 'function') {
      const query = matchMedia('(max-width: 1023px)');
      this.narrow.set(query.matches);
      const change = (e: MediaQueryListEvent) => {
        this.narrow.set(e.matches);
        this.overlayOpen.set(false);
      };
      query.addEventListener('change', change);
      inject(DestroyRef).onDestroy(() => query.removeEventListener('change', change));
    }
  }

  /**
   * The theme of the Display menu sets `data-theme` on `<html>`; "System" follows the operating system, also when it
   * changes. A printed page is always light (dark text on white paper). Nothing is written to the browser's storage
   * here: Prefs keeps only a choice of the person.
   */
  private followTheme(): void {
    const prefs = inject(Prefs);
    const systemDark = signal(false);
    const printing = signal(false);
    if (typeof matchMedia === 'function') {
      const destroy = inject(DestroyRef);
      const follow = (media: string, into: (on: boolean) => void) => {
        const query = matchMedia(media);
        into(query.matches === true);
        const change = (e: MediaQueryListEvent) => into(e.matches);
        query.addEventListener('change', change);
        destroy.onDestroy(() => query.removeEventListener('change', change));
      };
      follow('(prefers-color-scheme: dark)', (on) => systemDark.set(on));
      follow('print', (on) => printing.set(on));
      // Some browsers print without a change of the print query: set light before the page is laid out.
      const before = () => {
        printing.set(true);
        document.documentElement.setAttribute('data-theme', 'light');
      };
      const after = () => printing.set(false);
      window.addEventListener('beforeprint', before);
      window.addEventListener('afterprint', after);
      destroy.onDestroy(() => {
        window.removeEventListener('beforeprint', before);
        window.removeEventListener('afterprint', after);
      });
    }
    effect(() => {
      const theme = THEME_CHOICE && !printing() ? themeAttribute(prefs.theme(), systemDark()) : 'light';
      document.documentElement.setAttribute('data-theme', theme);
    });
  }

  protected toggleNav(): void {
    if (!this.narrow()) {
      this.navHidden.update((hidden) => !hidden);
      return;
    }
    const open = !this.overlayOpen();
    this.overlayOpen.set(open);
    if (open) {
      // Into the overlay, once it is drawn: its first link.
      whenDrawn(() => {
        if (this.overlayOpen()) {
          this.sideNav()?.nativeElement.querySelector<HTMLElement>('a, button')?.focus();
        }
      });
    }
  }

  /** Escape or a click beside it closes the overlay and puts the focus back on the button. */
  protected closeOverlay(): void {
    if (!this.narrow() || !this.overlayOpen()) {
      return;
    }
    this.overlayOpen.set(false);
    this.topBar()?.focusToggle();
  }

  /**
   * The focus left the overlay for another element of the page (Tab after its last link): close it, so the focus
   * is never on an element that the overlay covers (WCAG 2.4.11). The focus stays where it went.
   */
  protected leaveOverlay(e: FocusEvent): void {
    const to = e.relatedTarget;
    if (this.narrow() && this.overlayOpen() && to instanceof Node && !this.sideNav()?.nativeElement.contains(to)) {
      this.overlayOpen.set(false);
    }
  }

  /**
   * A link of the overlay opened its page (or the page shown, which the router skips): close the overlay. The focus
   * was on that link, which is now hidden: put it on the page, so the keyboard and a screen reader go on from there.
   */
  private closeAfterLink(): void {
    if (!this.overlayOpen()) {
      return;
    }
    this.overlayOpen.set(false);
    if (this.sideNav()?.nativeElement.contains(document.activeElement)) {
      this.host.nativeElement.querySelector<HTMLElement>('#content')?.focus();
    }
  }

  /** The skip link moves the focus to the page, without a navigation (the base URL would open another page). */
  protected skip(e: MouseEvent): void {
    e.preventDefault();
    this.host.nativeElement.querySelector<HTMLElement>('#content')?.focus();
  }

  /**
   * While the page that is opened downloads, the page being left is hidden. Without this, a user (or a test) could
   * type into it for a moment: the text is lost, and a filter field of a list even starts a new navigation that
   * cancels the one to the new page.
   */
  private follow(e: Event): void {
    if (e instanceof NavigationEnd) {
      this.url.set(e.urlAfterRedirects);
    }
    if (e instanceof NavigationEnd || e instanceof NavigationSkipped) {
      this.closeAfterLink();
    }
    if (e instanceof RouteConfigLoadStart) {
      this.setLoading(true);
    } else if (
      e instanceof NavigationEnd ||
      e instanceof NavigationError ||
      e instanceof NavigationSkipped ||
      (e instanceof NavigationCancel && !(e.code !== undefined && NAVIGATION_GOES_ON.includes(e.code)))
    ) {
      this.setLoading(false);
    }
  }

  private setLoading(on: boolean): void {
    this.loading.set(on);
    // At once, not at the next change detection: the next click or key press must not reach the page being left.
    const page = this.page()?.nativeElement;
    if (page) {
      page.hidden = on;
    }
  }
}

/** A navigation cancelled for these reasons is followed by another one: the page stays hidden until that one ends. */
const NAVIGATION_GOES_ON: readonly NavigationCancellationCode[] = [
  NavigationCancellationCode.SupersededByNewNavigation,
  NavigationCancellationCode.Redirect,
];
