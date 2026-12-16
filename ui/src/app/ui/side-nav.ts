import { ChangeDetectionStrategy, Component, ElementRef, ViewEncapsulation, computed, effect, inject, input, linkedSignal, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { AREA_GROUPS, AREA_ROUTE, AreaGroup, AreaItem, areaItemAt, areaLinks, hasArea, pathOf } from '../admin-items';
import { Auth, HOME_PAGE } from '../auth';
import { NAV_GROUPS, NavGroup, NavItem, currentItem, groupOf, isCurrent, workLinks } from '../nav-items';
import { profilesOf } from '../profile';
import { Icon } from './icon';
import { chevronDown } from './icons/chevron-down';
import { chevronLeft } from './icons/chevron-left';
import { chevronRight } from './icons/chevron-right';
import { Prefs } from './prefs';
import { whenDrawn } from './later';

interface Shown {
  readonly group: NavGroup | null;
  readonly items: readonly NavItem[];
}

interface AreaShown {
  readonly group: AreaGroup;
  readonly items: readonly AreaItem[];
}

/**
 * The side navigation of the shell (docs/design-system/layout.md): the brand, then the links in groups. All groups
 * are open by default; the person may close one (kept by Prefs, only then), and the group of the current page is
 * open whatever they chose. No counts, no pills, no icons on the links.
 *
 * The links are those of the person's profile (ADR 0064); the switch "All pages" at the bottom shows all of them
 * (kept by Prefs, only when the person uses it). The link of the page shown is always there. With sign-in off the
 * profile is "Everything": all links and no switch, as before.
 *
 * The Administration area (UX plan step U3, `admin-items.ts`) is a second navigation: "Back to Cairn", the link of
 * its index page, then the set-up pages in groups. The link "Administration" at the bottom of the work navigation
 * opens it, for the profiles that have it (Administrator, Data care, Everything) and with "All pages". The area
 * navigation shows on its index page; on a set-up page when the work navigation has no link for it (the short
 * navigation of an administrator or of Data care); and on any page of the area reached from the area. Elsewhere,
 * the work navigation shows, as before.
 *
 * A person who signed in has the link "Home" at the top of the work navigation (UX plan step U5).
 *
 * `<nav appSideNav class="c-sidenav" aria-label="Main" [url]="url()"></nav>`
 */
@Component({
  // On the native element, so it keeps its landmark role (docs/ui-design.md, shared components).
  selector: 'nav[appSideNav]',
  imports: [RouterLink, Icon],
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  template: `
    <a class="c-sidenav__brand" routerLink="/">
      <svg class="c-sidenav__mark" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
        <ellipse cx="12" cy="19.2" rx="9.2" ry="3" />
        <ellipse cx="11.4" cy="12.8" rx="6.6" ry="2.5" />
        <ellipse cx="12.7" cy="7.4" rx="4.4" ry="2" />
        <ellipse cx="11.9" cy="3" rx="2.3" ry="1.5" />
      </svg>
      Cairn
    </a>
    @if (inArea()) {
      <div class="c-sidenav__body">
        <a class="c-sidenav__back" routerLink="/" (click)="switching()"><app-icon [icon]="back" size="sm" />Back to Cairn</a>
        <ul class="c-nav__list">
          <li>
            <a class="c-nav__link" routerLink="/administration" [attr.aria-current]="onIndex() ? 'page' : null">Administration</a>
          </li>
        </ul>
        @for (g of areaShown(); track g.group; let i = $index) {
          <div class="c-nav__group">
            <span class="c-nav__group-label" [id]="'c-area-' + i">{{ g.group }}</span>
            <ul class="c-nav__list" [attr.aria-labelledby]="'c-area-' + i">
              @for (item of g.items; track item.route) {
                <li>
                  <a class="c-nav__link" [routerLink]="'/' + item.route" [attr.aria-current]="item === areaCurrent() ? 'page' : null">{{ item.label }}</a>
                </li>
              }
            </ul>
          </div>
        }
      </div>
    } @else {
    <div class="c-sidenav__body">
      @if (homeLink()) {
        <ul class="c-nav__list c-nav__home-list">
          <li><a class="c-nav__home" routerLink="/home" [attr.aria-current]="path() === home ? 'page' : null">Home</a></li>
        </ul>
      }
      @for (g of shown(); track g.group; let i = $index) {
        <div class="c-nav__group">
          @if (g.group; as name) {
            <button type="button" class="c-nav__group-toggle" [attr.aria-expanded]="isOpen(name)" [attr.aria-controls]="'c-nav-' + i" (click)="toggle(name)">
              <app-icon [icon]="chevron" size="sm" />{{ name }}
            </button>
          }
          <ul class="c-nav__list" [id]="'c-nav-' + i">
            @for (item of g.items; track item.route) {
              <li>
                <a class="c-nav__link" [routerLink]="'/' + item.route" [attr.aria-current]="item === current() ? 'page' : null">{{ item.label }}</a>
              </li>
            }
          </ul>
        </div>
      }
    </div>
    @if (areaLink() || tailored()) {
      <div class="c-sidenav__foot">
        @if (areaLink()) {
          <a class="c-sidenav__admin" routerLink="/administration" (click)="switching()">Administration<app-icon [icon]="forward" size="sm" /></a>
        }
        @if (tailored()) {
        <button type="button" role="switch" class="c-switch-row" [attr.aria-checked]="prefs.allPages()" (click)="prefs.setAllPages(!prefs.allPages())">
          <span class="c-switch" aria-hidden="true"></span>All pages<span class="c-switch__state" aria-hidden="true">{{ prefs.allPages() ? 'On' : 'Off' }}</span>
        </button>
        }
      </div>
    }
    }
  `,
  styles: `
    .c-sidenav { position: sticky; top: 0; height: 100vh; display: flex; flex-direction: column; background: var(--bg-app); border-right: var(--stroke-1) solid var(--border); overflow: hidden; z-index: var(--z-shell); }
    .c-sidenav__brand { display: flex; align-items: center; gap: var(--space-2); height: var(--topbar-height); padding: 0 var(--space-4); flex: none; color: var(--text-strong); font-weight: 600; font-size: 15px; text-decoration: none; }
    .c-sidenav__brand:hover { color: var(--text-strong); text-decoration: none; }
    .c-sidenav__brand:focus-visible { outline-offset: calc(-2 * var(--stroke-2)); }
    .c-sidenav__mark { width: 22px; height: 22px; fill: var(--accent); }
    .c-sidenav__body { flex: 1; overflow-y: auto; padding: var(--space-2) var(--space-2) var(--space-4); }
    .c-sidenav__foot { flex: none; display: flex; flex-direction: column; align-items: flex-start; gap: var(--space-1); padding: var(--space-2) var(--space-4); border-top: var(--stroke-1) solid var(--border); }
    .c-sidenav__admin, .c-sidenav__back { display: inline-flex; align-items: center; gap: var(--space-1); min-height: var(--control-sm); color: var(--text); }
    .c-sidenav__back { margin: 0 var(--space-2) var(--space-2); }
    .c-switch-row, .c-switch-row:hover { display: inline-flex; align-items: center; gap: var(--space-2); min-height: var(--control-sm); padding: 0; background: none; border: 0; color: var(--text); }
    .c-switch { position: relative; flex: none; width: 32px; height: 18px; border: var(--stroke-1) solid var(--border-control); border-radius: var(--radius-full); background: var(--bg-hover); }
    .c-switch::before { content: ''; position: absolute; top: 2px; left: 2px; width: 12px; height: 12px; border-radius: var(--radius-full); background: var(--border-control-hover); transition: transform var(--duration-base) var(--ease-standard); }
    [aria-checked='true'] > .c-switch { background: var(--accent); border-color: var(--accent); }
    [aria-checked='true'] > .c-switch::before { transform: translateX(14px); background: var(--text-on-accent); }
    .c-switch__state { font-size: 13px; color: var(--text-muted); min-width: 3ch; }
    .c-nav__group + .c-nav__group { margin-top: var(--space-3); }
    .c-nav__group-toggle, .c-nav__group-toggle:hover, .c-nav__group-label { display: flex; align-items: center; gap: var(--space-1); width: 100%; height: 28px; padding: 0 var(--space-2); background: none; border: 0; border-radius: var(--radius-md); color: var(--text-muted); font-size: 12px; font-weight: 600; text-align: left; }
    .c-nav__group-toggle:hover { color: var(--text-strong); }
    .c-nav__group-toggle .c-icon { transition: transform var(--duration-base) var(--ease-standard); }
    .c-nav__group-toggle[aria-expanded='false'] .c-icon { transform: rotate(-90deg); }
    .c-nav__list { list-style: none; padding: 0; margin: 2px 0 0; }
    .c-nav__group-toggle[aria-expanded='false'] + .c-nav__list { display: none; }
    .c-nav__home-list { margin-bottom: var(--space-3); }
    .c-nav__link, .c-nav__home { display: flex; align-items: center; min-height: var(--control-md); padding: 6px var(--space-2) 6px var(--space-3); border-radius: var(--radius-md); color: var(--text); text-decoration: none; }
    .c-nav__link:hover, .c-nav__home:hover { background: var(--bg-hover); color: var(--text-strong); text-decoration: none; }
    .c-nav__link[aria-current='page'], .c-nav__home[aria-current='page'] { background: var(--accent-soft); color: var(--text-strong); font-weight: 600; }
    @media (max-width: 1023px) {
      .c-sidenav { position: fixed; inset: 0 auto 0 0; width: var(--sidenav-width); height: auto; transform: translateX(-100%); visibility: hidden; box-shadow: var(--shadow-2); z-index: var(--z-drawer); transition: transform var(--duration-slow) var(--ease-standard), visibility 0s linear var(--duration-slow); }
      .c-shell[data-nav='open'] .c-sidenav { transform: none; visibility: visible; transition: transform var(--duration-slow) var(--ease-standard); }
    }
  `,
})
export class SideNav {
  /** The URL of the page shown: its link is the current one. */
  readonly url = input('/');

  private readonly auth = inject(Auth);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  protected readonly prefs = inject(Prefs);
  protected readonly chevron = chevronDown;
  protected readonly back = chevronLeft;
  protected readonly forward = chevronRight;
  /** A group the person closed while it held the current page: closed until the next page. */
  private readonly shutHere = signal<{ group: NavGroup; url: string } | null>(null);

  protected readonly current = computed(() => currentItem(this.url()));

  private readonly profiles = computed(() => profilesOf(this.auth.mode(), this.auth.user()?.roles));
  /** The group that holds the link of the page shown, in this navigation. */
  private readonly currentGroup = computed(() => {
    const item = this.current();
    return item ? groupOf(item, this.profiles(), this.prefs.allPages()) : undefined;
  });
  /**
   * "Home" (UX plan step U5) at the top of the work navigation, for a person who signed in. It is not one of
   * `NAV_ITEMS`: it has no group and no profile, and with sign-in off the navigation stays the one of before.
   */
  protected readonly homeLink = computed(() => this.auth.mode() === 'oidc');
  protected readonly home = HOME_PAGE;
  /** The navigation follows a profile, so the switch "All pages" is there. */
  protected readonly tailored = computed(() => !this.profiles().includes('everything'));

  /** The link "Administration" is at the bottom of the work navigation. */
  protected readonly areaLink = computed(() => hasArea(this.profiles()) || this.prefs.allPages());

  private readonly areaItems = computed(() => areaLinks(this.auth, this.profiles(), this.prefs.allPages()));
  protected readonly path = computed(() => pathOf(this.url()));
  protected readonly onIndex = computed(() => this.path() === AREA_ROUTE);
  protected readonly areaCurrent = computed(() => areaItemAt(this.path(), this.areaItems()));

  /** The area navigation shows (see the class comment). It stays while the person goes from page to page of the area. */
  protected readonly inArea = linkedSignal<{ path: string; item: AreaItem | undefined; work: boolean }, boolean>({
    source: () => {
      const path = this.path();
      const profiles = this.profiles();
      // The work navigation of this person has a link for this page (without counting the page shown).
      const work = !hasArea(profiles) || workLinks(this.auth, profiles, this.prefs.allPages()).some((i) => isCurrent(i, path));
      return { path, item: this.areaCurrent(), work };
    },
    computation: ({ path, item, work }, previous) => path === AREA_ROUTE || (item !== undefined && (previous?.value === true || !work)),
  });

  protected readonly areaShown = computed<readonly AreaShown[]>(() =>
    AREA_GROUPS.map((group) => ({ group, items: this.areaItems().filter((i) => i.group === group) })).filter((g) => g.items.length > 0),
  );

  protected readonly shown = computed<readonly Shown[]>(() => {
    const profiles = this.profiles();
    const all = this.prefs.allPages();
    const visible = workLinks(this.auth, profiles, all, this.current());
    // A link moved to another group for this profile (`groupOf`) comes after the links of that group.
    const own = (group: NavGroup | null) => visible.filter((i) => i.group === group && groupOf(i, profiles, all) === group);
    const moved = (group: NavGroup | null) => visible.filter((i) => i.group !== group && groupOf(i, profiles, all) === group);
    return [null, ...NAV_GROUPS]
      .map((group) => ({ group, items: [...own(group), ...moved(group)] }))
      .filter((g) => g.items.length > 0);
  });

  /** "Administration" or "Back to Cairn" was followed: the link that had the focus goes away with its navigation. */
  private refocus = false;

  constructor() {
    // The other navigation replaced the one whose link had the focus, so the focus fell to the body: put it on the
    // current link of the new navigation, so the keyboard and a screen reader go on from there (WCAG 2.4.3).
    effect(() => {
      this.inArea();
      if (!this.refocus) {
        return;
      }
      this.refocus = false;
      // Once the new navigation is drawn.
      whenDrawn(() => {
        const active = document.activeElement;
        if (active && active !== document.body && active.isConnected) {
          return;
        }
        const nav = this.host.nativeElement;
        (nav.querySelector<HTMLElement>('.c-sidenav__body a[aria-current=page]') ?? nav.querySelector<HTMLElement>('.c-sidenav__body a'))?.focus();
      });
    });
  }

  protected switching(): void {
    this.refocus = true;
  }

  protected isOpen(group: NavGroup): boolean {
    if (group === this.currentGroup()) {
      const shut = this.shutHere();
      return !(shut && shut.group === group && shut.url === this.url());
    }
    return this.prefs.isGroupOpen(group);
  }

  protected toggle(group: NavGroup): void {
    const open = this.isOpen(group);
    this.prefs.setGroupOpen(group, !open);
    this.shutHere.set(open && group === this.currentGroup() ? { group, url: this.url() } : null);
  }
}
