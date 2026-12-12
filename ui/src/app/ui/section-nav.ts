import { LocationStrategy } from '@angular/common';
import { ChangeDetectionStrategy, Component, DestroyRef, ElementRef, ViewEncapsulation, effect, inject, input, signal, untracked } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { NavigationEnd, Router } from '@angular/router';
import { filter, map } from 'rxjs';

/** A section the navigation links to: its `id` and the words of its `h2`. */
export interface SectionLink {
  readonly id: string;
  readonly label: string;
}

/** The sections of `root` that show an `h2`, in page order. */
export function sectionsOf(root: ParentNode): SectionLink[] {
  return Array.from(root.querySelectorAll<HTMLElement>('section.c-section[id]')).flatMap((s) => {
    const label = s.querySelector('h2')?.textContent?.replace(/\s+/g, ' ').trim();
    return label ? [{ id: s.id, label }] : [];
  });
}

const same = (a: readonly SectionLink[], b: readonly SectionLink[]) => a.length === b.length && a.every((s, i) => s.id === b[i].id && s.label === b[i].label);

/**
 * The section navigation of an item page: one link per section of `root` (`section[appSection]` with an `id` and an
 * `h2`), with the words of its heading. A link moves the focus to the heading of
 * its section, so the keyboard goes on from there. It follows the page: a panel that shows its heading later (they
 * load on their own) gets its link then. The words "section" after each link are for screen readers, so the link
 * is not taken for a link of the side navigation ("Software").
 *
 * The links wrap: none is out of sight. It stays in view only when the window has room for it (not in a narrow or
 * low window, or zoomed in), and then the page scrolls a focused element or a section below it (WCAG 2.4.11): its
 * height is kept in `--section-nav-offset` on the root element, which `html { scroll-padding-top }` adds.
 *
 * `<nav appSectionNav [root]="main"></nav>`
 */
@Component({
  selector: 'nav[appSectionNav]',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-section-nav', 'aria-label': 'Sections', '(window:resize)': 'measure()' },
  template: `
    <ul>
      @for (s of sections(); track s.id) {
        <li>
          <a [href]="base() + '#' + s.id" (click)="go($event, s.id)">{{ s.label }}<span class="u-sr-only"> section</span></a>
        </li>
      }
    </ul>
  `,
  styles: `
    .c-section-nav { display: block; margin: 0 0 var(--space-6); padding: var(--space-1) 0; background: var(--bg-surface); border-bottom: var(--stroke-1) solid var(--border); }
    @media (min-width: 768px) and (min-height: 600px) { .c-section-nav { position: sticky; top: var(--topbar-height); z-index: var(--z-sticky); } }
    .c-section-nav ul { display: flex; flex-wrap: wrap; gap: 0 var(--space-4); margin: 0; padding: 0; list-style: none; }
    .c-section-nav a { display: inline-flex; align-items: center; min-height: var(--section-nav-height); color: var(--text-muted); font-size: 13px; text-decoration: none; white-space: nowrap; }
    .c-section-nav a:hover { color: var(--text-link-hover); text-decoration: underline; }
    .c-section-nav a:focus-visible { outline-offset: calc(-1 * var(--stroke-2)); }
    @media print { .c-section-nav { display: none !important; } }
  `,
})
export class SectionNav {
  /** The element that holds the sections. */
  readonly root = input.required<HTMLElement>();

  private readonly router = inject(Router);
  private readonly location = inject(LocationStrategy);
  private readonly destroyRef = inject(DestroyRef);
  private readonly nav = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
  protected readonly sections = signal<SectionLink[]>([]);
  /** The address of the page without its fragment, so a link also opens its section in a new tab. */
  protected readonly base = toSignal(
    this.router.events.pipe(
      filter((e) => e instanceof NavigationEnd),
      map(() => this.page()),
    ),
    { initialValue: this.page() },
  );

  constructor() {
    // The observer also answers once when the navigation is first laid out.
    if (typeof ResizeObserver !== 'undefined') {
      const observer = new ResizeObserver(() => this.measure());
      observer.observe(this.nav);
      this.destroyRef.onDestroy(() => observer.disconnect());
    }
    this.destroyRef.onDestroy(() => document.documentElement.style.removeProperty('--section-nav-offset'));
    effect((onCleanup) => {
      const root = this.root();
      untracked(() => {
        const read = () => {
          const found = sectionsOf(root);
          if (!same(found, this.sections())) {
            this.sections.set(found);
          }
        };
        read();
        if (typeof MutationObserver !== 'undefined') {
          const observer = new MutationObserver(read);
          observer.observe(root, { childList: true, subtree: true, characterData: true });
          onCleanup(() => observer.disconnect());
        }
      });
    });
  }

  /** Move the focus to the heading of the section (it scrolls into view), without a new address. */
  protected go(event: MouseEvent, id: string): void {
    if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) {
      return; // a new tab or window opens the address
    }
    const heading = Array.from(this.root().querySelectorAll('section.c-section[id]'))
      .find((s) => s.id === id)
      ?.querySelector('h2');
    if (!heading) {
      return;
    }
    event.preventDefault();
    if (!heading.hasAttribute('tabindex')) {
      heading.setAttribute('tabindex', '-1');
    }
    heading.focus();
  }

  /** Keep the height the navigation covers under the top bar (0 when it scrolls away with the page). */
  protected measure(): void {
    const sticky = getComputedStyle(this.nav).position === 'sticky';
    document.documentElement.style.setProperty('--section-nav-offset', `${sticky ? this.nav.offsetHeight : 0}px`);
  }

  private page(): string {
    return this.location.prepareExternalUrl(this.router.url.split('#')[0]);
  }
}
