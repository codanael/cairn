import { ChangeDetectionStrategy, Component, ElementRef, ViewEncapsulation, computed, inject, input, output, signal, viewChild } from '@angular/core';
import { Router } from '@angular/router';
import { Auth } from '../auth';
import { BellButton } from '../bell-button';
import { OrgScope } from '../org-scope';
import { Combobox } from './combobox';
import { Icon } from './icon';
import { building2 } from './icons/building-2';
import { calendar } from './icons/calendar';
import { chevronDown } from './icons/chevron-down';
import { logOut } from './icons/log-out';
import { menu } from './icons/menu';
import { panelLeft } from './icons/panel-left';
import { search } from './icons/search';
import { Prefs } from './prefs';
import { ScopePanel } from './scope-panel';
import { DisplayPanel, PastDatePanel } from './top-bar-panels';

/** The controls of the toolbar of the top bar, in order. */
type Tool = 'scope' | 'past' | 'bell' | 'display' | 'sign-out';
type Panel = 'scope' | 'past' | 'bell' | 'display';

/**
 * Where Enter in "Find an item" goes: a CVE id opens the page of that vulnerability (UX plan step U8), other words go
 * to the item list, searched everywhere (name, attributes, identifiers). Here, not in the suggestions, so that it works
 * before they are loaded.
 */
export function findUrl(text: string): string | null {
  const cve = /^\s*cve-(\d{4})-(\d{4,7})\s*$/i.exec(text);
  if (cve) {
    return `/vulnerabilities/CVE-${cve[1]}-${cve[2]}`;
  }
  const words = text.trim().replace(/\s+/g, ' ');
  return words ? `/?in=everywhere&q=${encodeURIComponent(words)}` : null;
}

/**
 * The top bar of the shell (docs/design-system/layout.md): the navigation button, "Find an item" (with suggestions,
 * loaded on its first use), then a toolbar with the organization scope (only for a person who reads more than one
 * organization, UX plan step U18; its panel is loaded on first use), the past-date control, the Display menu and the person who is signed
 * in with "Sign out", as visible text. For a person of Cairn who signed in, the bell after the past date: the count of
 * their unread notifications (`bell-button.ts`, loaded when the page is idle; ADR 0073). Names here avoid the words
 * pages use (docs/ui-design.md).
 *
 * The toolbar is one stop of the Tab key (WAI-ARIA APG toolbar): Left and Right move between its buttons, Home and
 * End jump. Tab reaches "Sign out" first, so the order of the Tab key stays navigation, "Find an item", "Sign out",
 * page.
 *
 * `<header appTopBar class="top c-topbar" [nav]="true" [navExpanded]="open" (navToggle)="..."></header>`
 */
@Component({
  // On the native element, so it keeps its landmark role (docs/ui-design.md, shared components).
  selector: 'header[appTopBar]',
  imports: [BellButton, Combobox, DisplayPanel, Icon, PastDatePanel, ScopePanel],
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { '(keydown)': 'toolKey($event)', '(document:keydown)': 'findKey($event)', '(document:click)': 'outside($event)' },
  template: `
    @if (nav()) {
      <button #toggle type="button" class="c-topbar__icon-btn" [attr.aria-expanded]="navExpanded()" aria-controls="c-sidenav" (click)="navToggle.emit()">
        <app-icon [icon]="narrow() ? menuIcon : panelIcon" /><span class="u-sr-only">Navigation</span>
      </button>
      <div class="c-topbar__search" role="search" aria-label="Find an item">
        <app-icon [icon]="searchIcon" />
        <label class="u-sr-only" for="c-find">Find an item</label>
        <input #find id="c-find" type="search" class="c-topbar__input" autocomplete="off" placeholder="Find an item, a CVE, a page…" aria-keyshortcuts="Control+K Meta+K" (keydown.enter)="go($event, find)" />
        @defer (on interaction(find); prefetch on idle) {
          <app-combobox [input]="find" />
        }
      </div>
    } @else {
      <span class="c-topbar__brand">
        <svg class="c-sidenav__mark" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
          <ellipse cx="12" cy="19.2" rx="9.2" ry="3" />
          <ellipse cx="11.4" cy="12.8" rx="6.6" ry="2.5" />
          <ellipse cx="12.7" cy="7.4" rx="4.4" ry="2" />
          <ellipse cx="11.9" cy="3" rx="2.3" ry="1.5" />
        </svg>
        Cairn
      </span>
    }
    <div class="c-topbar__end" [attr.role]="nav() ? 'toolbar' : null" [attr.aria-label]="nav() ? (scope.visible() ? 'Scope, date, display and account' : 'Date, display and account') : null">
      @if (nav() && scope.visible()) {
        <div class="c-topbar__pop" (focusout)="leave($event)">
          <button type="button" class="c-topbar__scope c-topbar__tool" data-tool="scope" [attr.tabindex]="tab('scope')" aria-controls="c-scope" [attr.aria-expanded]="panel() === 'scope'" (click)="togglePanel('scope')" (focus)="current.set('scope')" [title]="'Organizations: ' + scope.label()">
            <app-icon [icon]="scopeIcon" /><span class="u-sr-only">Organizations: </span><span class="c-topbar__scope-text">{{ scope.label() }}</span>
            <app-icon class="c-topbar__scope-more" [icon]="chevronIcon" size="sm" />
          </button>
          @if (panel() === 'scope') {
            <div id="c-scope" class="c-topbar__panel" role="group" aria-label="Scope">
              @defer (on immediate) {
                <app-scope-panel (done)="closePanel()" />
              }
            </div>
          }
        </div>
      }
      @if (nav()) {
        <div class="c-topbar__pop" (focusout)="leave($event)">
          <button type="button" class="c-topbar__icon-btn c-topbar__tool" data-tool="past" [attr.tabindex]="tab('past')" aria-controls="c-past" [attr.aria-expanded]="panel() === 'past'" (click)="togglePanel('past')" (focus)="current.set('past')">
            <app-icon [icon]="calendarIcon" /><span class="u-sr-only">Past date</span>
          </button>
          @if (panel() === 'past') {
            <div id="c-past" class="c-topbar__panel" role="group" aria-label="Past date">
              @defer (on immediate) {
                <app-past-date-panel (done)="panel.set(null)" />
              }
            </div>
          }
        </div>
        @if (auth.user()) {
          @defer (on idle) {
            <app-bell [open]="panel() === 'bell'" [tabStop]="tab('bell')" (toggled)="togglePanel('bell')" (focused)="current.set('bell')" (done)="panel.set(null)" (focusout)="leave($event)" />
          }
        }
        <div class="c-topbar__pop" (focusout)="leave($event)">
          <button type="button" class="c-topbar__display c-topbar__tool" data-tool="display" [attr.tabindex]="tab('display')" aria-controls="c-display" [attr.aria-expanded]="panel() === 'display'" (click)="togglePanel('display')" (focus)="current.set('display')">
            Display <app-icon [icon]="chevronIcon" size="sm" />
          </button>
          @if (panel() === 'display') {
            <div id="c-display" class="c-topbar__panel" role="group" aria-label="Display">
              @defer (on immediate) {
                <app-display-panel />
              }
            </div>
          }
        </div>
      }
      @if (auth.user(); as me) {
        <span class="c-topbar__person">{{ auth.displayName() }}</span>
        @if (me.roles.length > 0) {
          <span class="c-topbar__roles">{{ me.roles.join(', ') }}</span>
        }
        <button type="button" class="c-topbar__sign-out c-topbar__tool" data-tool="sign-out" [attr.tabindex]="nav() ? tab('sign-out') : null" (focus)="current.set('sign-out')" (click)="auth.signOut()" title="Sign out"><app-icon class="c-topbar__out-icon" [icon]="signOutIcon" /><span class="c-topbar__out-text">Sign out</span></button>
      }
    </div>
  `,
  styles: [
    `
    .c-topbar { position: sticky; top: 0; z-index: var(--z-shell); display: flex; align-items: center; gap: var(--space-3); height: var(--topbar-height); padding: 0 var(--space-4) 0 var(--space-3); background: var(--bg-surface); border-bottom: var(--stroke-1) solid var(--border); }
    .c-topbar__brand { display: flex; align-items: center; gap: var(--space-2); padding-left: var(--space-1); color: var(--text-strong); font-weight: 600; font-size: 15px; }
    .c-topbar__brand .c-sidenav__mark { width: 22px; height: 22px; fill: var(--accent); }
    .c-topbar__icon-btn, .c-topbar__icon-btn:hover { display: inline-flex; align-items: center; justify-content: center; width: var(--control-md); height: var(--control-md); padding: 0; border-color: transparent; background: none; color: var(--text); }
    .c-topbar__icon-btn:hover, .c-topbar__icon-btn[aria-expanded='true'] { background: var(--bg-hover); }
    .c-topbar__search { position: relative; flex: 1; max-width: 560px; display: flex; align-items: center; }
    .c-topbar__search > app-icon { position: absolute; left: var(--space-2); display: flex; color: var(--text-muted); pointer-events: none; }
    .c-topbar__input { box-sizing: border-box; width: 100%; min-width: 0; padding-left: var(--space-8); padding-right: var(--space-8); }
    .c-topbar__end { display: flex; align-items: center; gap: var(--space-3); margin-left: auto; white-space: nowrap; }
    .c-topbar__roles { color: var(--text-muted); font-size: 13px; }
    @media (max-width: 1023px) {
      .c-topbar { gap: var(--space-2); padding-right: var(--space-2); }
      .c-topbar__roles, .c-topbar__display .c-icon { display: none; }
      .c-topbar__end { min-width: 0; gap: var(--space-2); }
      .c-topbar__person { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
      .c-topbar__input { padding-right: var(--space-2); }
      .c-topbar__display, .c-topbar__sign-out { padding: 5px var(--space-2); }
    }
    `,
    `
    .c-topbar__pop { position: relative; display: flex; flex: none; }
    .c-topbar__display, .c-topbar__scope { display: inline-flex; align-items: center; gap: var(--space-1); }
    .c-topbar__out-icon { display: none; }
    .c-topbar__scope-text { max-width: 24ch; overflow: hidden; text-overflow: ellipsis; }
    @media (max-width: 1023px) {
      /* Icon only: the size of the other icon buttons of the top bar, and its name as a tooltip. */
      .c-topbar__scope { justify-content: center; width: var(--control-md); height: var(--control-md); padding: 0; }
      .c-topbar__scope-more { display: none; }
      .c-topbar__scope-text { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
    }
    /* The scope and the bell are two more buttons: at 320 px (WCAG 1.4.10) the toolbar keeps every button, tighter. */
    @media (max-width: 400px) {
      .c-topbar, .c-topbar__end { gap: var(--space-1); }
      .c-topbar { padding: 0 var(--space-1); }
      .c-topbar__display { padding: 5px var(--space-1); }
      .c-topbar__sign-out { display: inline-flex; align-items: center; justify-content: center; flex: none; width: var(--control-md); height: var(--control-md); padding: 0; }
      .c-topbar__out-icon { display: inline-flex; }
      .c-topbar__out-text { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
      .c-topbar__person { display: none; }
    }
    .c-topbar__panel { position: absolute; top: calc(100% + var(--space-2)); right: 0; z-index: var(--z-dropdown); box-sizing: border-box; width: 288px; max-width: calc(100vw - 2 * var(--space-2)); padding: var(--space-3); background: var(--bg-raised); border: var(--stroke-1) solid var(--border); border-radius: var(--radius-lg); box-shadow: var(--shadow-1); white-space: normal; }
    /* A narrow window: under its button a panel would start off the screen (WCAG 1.4.10), so it spans the window. */
    @media (max-width: 639px) {
      .c-topbar__panel { position: fixed; top: calc(var(--topbar-height) + var(--space-2)); left: var(--space-2); right: var(--space-2); width: auto; max-width: none; max-height: calc(100dvh - var(--topbar-height) - 2 * var(--space-2)); overflow-y: auto; }
    }
    `,
  ],
})
export class TopBar {
  /** The navigation is there (the person may see Cairn's pages). */
  readonly nav = input(false);
  /** The navigation shows: side column on a wide window, overlay open on a narrow one. */
  readonly navExpanded = input(false);
  /** A narrow window (below 1024 px): the navigation is an overlay. */
  readonly narrow = input(false);
  readonly navToggle = output();

  protected readonly auth = inject(Auth);
  protected readonly prefs = inject(Prefs);
  protected readonly scope = inject(OrgScope);
  private readonly router = inject(Router);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
  private readonly find = viewChild<ElementRef<HTMLInputElement>>('find');
  private readonly toggle = viewChild<ElementRef<HTMLButtonElement>>('toggle');
  protected readonly menuIcon = menu;
  protected readonly signOutIcon = logOut;
  protected readonly panelIcon = panelLeft;
  protected readonly searchIcon = search;
  protected readonly calendarIcon = calendar;
  protected readonly scopeIcon = building2;
  protected readonly chevronIcon = chevronDown;
  /** The panel open under a button of the toolbar. */
  protected readonly panel = signal<Panel | null>(null);
  /** The button of the toolbar that the Tab key reaches (the last one used; "Sign out" at first). */
  protected readonly current = signal<Tool | null>(null);
  private readonly stop = computed<Tool>(() => this.current() ?? (this.auth.user() ? 'sign-out' : 'past'));

  /** Puts the focus back on the navigation button (after the overlay closes). */
  focusToggle(): void {
    this.toggle()?.nativeElement.focus();
  }

  protected tab(tool: Tool): number {
    return this.stop() === tool ? 0 : -1;
  }

  protected go(event: Event, input: HTMLInputElement): void {
    if (event.defaultPrevented) {
      return; // the suggestions opened the chosen item
    }
    const url = findUrl(input.value);
    if (url) {
      input.value = '';
      void this.router.navigateByUrl(url);
    }
  }

  protected togglePanel(which: Panel): void {
    const open = this.panel() !== which;
    this.panel.set(open ? which : null);
  }

  /** Left, Right, Home and End move between the buttons of the toolbar; Escape closes an open panel. */
  protected toolKey(e: KeyboardEvent): void {
    if (e.key === 'Escape' && this.panel()) {
      e.preventDefault();
      this.closePanel();
      return;
    }
    const target = e.target as HTMLElement;
    if (!target.classList.contains('c-topbar__tool')) {
      return; // a field of a panel keeps its keys
    }
    const tools = Array.from(this.host.querySelectorAll<HTMLElement>('.c-topbar__tool'));
    const at = tools.indexOf(target);
    const to: Record<string, number> = { ArrowRight: at + 1, ArrowLeft: at - 1, Home: 0, End: tools.length - 1 };
    if (e.key in to) {
      e.preventDefault();
      tools[(to[e.key] + tools.length) % tools.length].focus();
    }
  }

  /** The focus left a panel and its button for another part of the page: the panel closes. */
  protected leave(e: FocusEvent): void {
    const to = e.relatedTarget;
    if (this.panel() && to instanceof Node && !(e.currentTarget as HTMLElement).contains(to)) {
      this.panel.set(null);
    }
  }

  protected outside(e: Event): void {
    const target = e.target as Element | null;
    if (this.panel() && !(target instanceof Element && target.closest('.c-topbar__pop'))) {
      this.panel.set(null);
    }
  }

  /**
   * Ctrl+K (Cmd+K on a Mac) puts the focus on "Find an item", from anywhere (UX plan step U8): a key with a modifier
   * is not a key of one character (WCAG 2.1.4). "/" does too, only when the person turned it on in the Display menu.
   */
  protected findKey(e: KeyboardEvent): void {
    if (e.defaultPrevented || !this.nav()) {
      return;
    }
    // The target is the document itself when no element has the focus: it has no closest().
    const target = e.target;
    const inField =
      target instanceof Element &&
      !!target.closest('input, textarea, select, [contenteditable]:not([contenteditable="false"])');
    if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === 'k') {
      // On a Mac, Ctrl+K in a text field deletes to the end of the line: it stays with the field there.
      if (!(e.ctrlKey && !e.metaKey && inField && /Macintosh|iPhone|iPad/.test(navigator.userAgent))) {
        this.focusFind(e);
      }
      return;
    }
    if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey || !this.prefs.slashKey()) {
      return;
    }
    if (inField) {
      return; // the key types a "/"
    }
    this.focusFind(e);
  }

  private focusFind(e: KeyboardEvent): void {
    const find = this.find()?.nativeElement;
    if (find) {
      e.preventDefault();
      find.focus();
      find.select();
    }
  }

  /** Closes the open panel and puts the focus back on its button. */
  protected closePanel(): void {
    const which = this.panel();
    this.panel.set(null);
    this.host.querySelector<HTMLElement>(`[data-tool="${which}"]`)?.focus();
  }
}
