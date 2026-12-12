import { ChangeDetectionStrategy, Component, ElementRef, ViewEncapsulation, inject, input, output, viewChild } from '@angular/core';
import { Router } from '@angular/router';
import { Auth } from '../auth';
import { Icon } from './icon';
import { menu } from './icons/menu';
import { panelLeft } from './icons/panel-left';
import { search } from './icons/search';

/** The words of "Find an item" go to the item list, searched everywhere (name, attributes, identifiers). */
export function findUrl(text: string): string | null {
  const words = text.trim().replace(/\s+/g, ' ');
  return words ? `/?in=everywhere&q=${encodeURIComponent(words)}` : null;
}

/** Keys typed in these elements are text, not the "/" shortcut. */
function typesText(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) {
    return false;
  }
  return target.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName);
}

/**
 * The top bar of the shell: the navigation button, "Find an item" (key "/"), and the person who is signed in with
 * "Sign out", as visible text (docs/design-system/layout.md). Names here avoid the words pages use (docs/ui-design.md).
 *
 * `<header appTopBar class="top c-topbar" [nav]="true" [navExpanded]="open" (navToggle)="..."></header>`
 */
@Component({
  // On the native element, so it keeps its landmark role (docs/ui-design.md, shared components).
  selector: 'header[appTopBar]',
  imports: [Icon],
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { '(document:keydown)': 'shortcut($event)' },
  template: `
    @if (nav()) {
      <button #toggle type="button" class="c-topbar__icon-btn" [attr.aria-expanded]="navExpanded()" aria-controls="c-sidenav" (click)="navToggle.emit()">
        <app-icon [icon]="narrow() ? menuIcon : panelIcon" /><span class="u-sr-only">Navigation</span>
      </button>
      <div class="c-topbar__search" role="search" aria-label="Find an item">
        <app-icon [icon]="searchIcon" />
        <label class="u-sr-only" for="c-find">Find an item</label>
        <input #find id="c-find" type="search" class="c-topbar__input" autocomplete="off" placeholder="Find an item" (keydown.enter)="go(find)" />
        <kbd class="c-topbar__kbd" aria-hidden="true">/</kbd>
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
    @if (auth.user(); as me) {
      <div class="c-topbar__end">
        <span class="c-topbar__person">{{ auth.displayName() }}</span>
        @if (me.roles.length > 0) {
          <span class="c-topbar__roles">{{ me.roles.join(', ') }}</span>
        }
        <button type="button" class="c-topbar__sign-out" (click)="auth.signOut()">Sign out</button>
      </div>
    }
  `,
  styles: `
    .c-topbar { position: sticky; top: 0; z-index: var(--z-shell); display: flex; align-items: center; gap: var(--space-3); height: var(--topbar-height); padding: 0 var(--space-4) 0 var(--space-3); background: var(--bg-surface); border-bottom: var(--stroke-1) solid var(--border); }
    .c-topbar__brand { display: flex; align-items: center; gap: var(--space-2); padding-left: var(--space-1); color: var(--text-strong); font-weight: 600; font-size: 15px; }
    .c-topbar__brand .c-sidenav__mark { width: 22px; height: 22px; fill: var(--accent); }
    .c-topbar__icon-btn, .c-topbar__icon-btn:hover { display: inline-flex; align-items: center; justify-content: center; width: var(--control-md); height: var(--control-md); padding: 0; border-color: transparent; background: none; color: var(--text); }
    .c-topbar__icon-btn:hover { background: var(--bg-hover); }
    .c-topbar__search { position: relative; flex: 1; max-width: 560px; display: flex; align-items: center; }
    .c-topbar__search > app-icon { position: absolute; left: var(--space-2); display: flex; color: var(--text-muted); pointer-events: none; }
    .c-topbar__input { box-sizing: border-box; width: 100%; min-width: 0; padding-left: var(--space-8); padding-right: var(--space-8); }
    .c-topbar__kbd { position: absolute; right: var(--space-2); padding: 0 var(--space-1); border: var(--stroke-1) solid var(--border); border-radius: var(--radius-sm); color: var(--text-muted); font-size: 12px; line-height: 16px; pointer-events: none; }
    .c-topbar__end { display: flex; align-items: center; gap: var(--space-3); margin-left: auto; white-space: nowrap; }
    .c-topbar__roles { color: var(--text-muted); font-size: 13px; }
    @media (max-width: 1023px) {
      .c-topbar__roles { display: none; }
      .c-topbar__end { min-width: 0; }
      .c-topbar__person { overflow: hidden; text-overflow: ellipsis; }
      .c-topbar__kbd { display: none; }
      .c-topbar__input { padding-right: var(--space-2); }
    }
  `,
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
  private readonly router = inject(Router);
  private readonly find = viewChild<ElementRef<HTMLInputElement>>('find');
  private readonly toggle = viewChild<ElementRef<HTMLButtonElement>>('toggle');
  protected readonly menuIcon = menu;
  protected readonly panelIcon = panelLeft;
  protected readonly searchIcon = search;

  /** Puts the focus back on the navigation button (after the overlay closes). */
  focusToggle(): void {
    this.toggle()?.nativeElement.focus();
  }

  protected go(input: HTMLInputElement): void {
    const url = findUrl(input.value);
    if (url) {
      input.value = '';
      void this.router.navigateByUrl(url);
    }
  }

  /** "/" anywhere but in a field focuses "Find an item". */
  protected shortcut(e: KeyboardEvent): void {
    const find = this.find()?.nativeElement;
    if (!find || e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey || typesText(e.target)) {
      return;
    }
    e.preventDefault();
    find.focus();
  }
}
