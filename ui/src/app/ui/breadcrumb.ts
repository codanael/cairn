import { ChangeDetectionStrategy, Component, ViewEncapsulation, input } from '@angular/core';
import { RouterLink } from '@angular/router';

/** One step of a breadcrumb: its words, and its link (none for the current page). */
export interface Crumb {
  readonly label: string;
  readonly link?: string | readonly unknown[];
}

/**
 * Where the page sits (docs/design-system/components/Breadcrumb): the list, the parent items, then the current
 * page, which is not a link and is cut at 32 characters (the full name is the title under it). The slashes
 * between the steps are drawn by the style, so screen readers do not read them.
 *
 * `<nav appBreadcrumb [crumbs]="[{ label: 'Organizations', link: '/organizations' }, { label: name }]"></nav>`
 */
@Component({
  // On the native element, so it keeps its landmark role.
  selector: 'nav[appBreadcrumb]',
  imports: [RouterLink],
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-breadcrumb', '[attr.aria-label]': 'label()' },
  template: `
    <ol>
      @for (c of crumbs(); track $index; let last = $last) {
        <li>
          @if (last || !c.link) {
            <span [attr.aria-current]="last ? 'page' : null" [attr.title]="last ? c.label : null">{{ c.label }}</span>
          } @else {
            <a [routerLink]="c.link">{{ c.label }}</a>
          }
        </li>
      }
    </ol>
  `,
  styles: `
    .c-breadcrumb ol { display: flex; flex-wrap: wrap; list-style: none; padding: 0; margin: 0; font-size: 13px; line-height: 20px; color: var(--text-muted); }
    .c-breadcrumb li { display: inline-flex; align-items: center; min-width: 0; }
    .c-breadcrumb li + li::before { content: '/' / ''; margin: 0 var(--space-2); color: var(--text-muted); }
    .c-breadcrumb a { color: var(--text-muted); text-decoration: none; }
    .c-breadcrumb a:hover { color: var(--text-link-hover); text-decoration: underline; }
    .c-breadcrumb [aria-current='page'] { color: var(--text); max-width: 32ch; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  `,
})
export class Breadcrumb {
  readonly crumbs = input.required<readonly Crumb[]>();
  /** The name of the navigation, when "Breadcrumb" does not say what the steps are (e.g. "Belongs to"). */
  readonly label = input('Breadcrumb');
}
