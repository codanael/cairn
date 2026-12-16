import { Component, computed, inject, input, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { SavedQuery } from './api';
import { BuiltInView, SAVED_VIEW, VIEW_HOST, VIEW_NAMES } from './items-view';
import { SavedQueriesApi } from './saved-queries-api';
import { runView } from './items-view-run';
import { Menu, MenuItem } from './ui/menu';

/** The saved searches offered in the picker, at most; "All saved searches…" opens the others. */
const SHOWN = 15;

/**
 * The view picker of the item list (UX plan idea 8, step U9): "All items", the built-in views, then the saved
 * searches the person starred and those shared with them. Each choice is a link: it changes the address
 * (`?view=`), keeps the filters and goes back to the first page. The item list loads it after itself (`@defer`), and
 * runs its views with the code this picker brings (`VIEW_HOST`).
 */
@Component({
  selector: 'app-items-view-picker',
  imports: [Menu, MenuItem, RouterLink],
  styles: `
    :host { display: flex; flex-wrap: wrap; align-items: baseline; gap: var(--space-1) var(--space-3); margin-bottom: var(--space-2); }
    .c-menu__item[aria-current='true'] { font-weight: 600; }
    .c-views__note { color: var(--text-muted); }
  `,
  template: `
    <app-menu [label]="'View: ' + name()" align="start">
      @for (v of builtIns(); track v) {
        <a appMenuItem routerLink="/" [queryParams]="{ view: v, offset: null }" queryParamsHandling="merge" [attr.aria-current]="v === shown() ? 'true' : null">{{ names[v] }}</a>
      }
      @for (q of saved(); track q.code) {
        <a appMenuItem routerLink="/" [queryParams]="{ view: prefix + q.code, offset: null }" queryParamsHandling="merge" [attr.aria-current]="prefix + q.code === shown() ? 'true' : null">{{ q.name }}</a>
      }
      <a appMenuItem routerLink="/saved-searches">All saved searches…</a>
    </app-menu>
    @if (shown() === 'mine') {
      <span class="c-views__note">The items where you or one of your teams is the owner, a business or technical owner, or the support team.</span>
    } @else if (shown() === 'changed') {
      <span class="c-views__note">The items changed in the last 7 days, the latest first.</span>
    } @else if (savedCode(); as code) {
      <span class="c-views__note">The items of a saved search. <a [routerLink]="['/saved-searches', code]">Open the saved search</a></span>
    }
  `,
})
export class ItemsViewPicker {
  /** The view in the address (`mine`, `saved:<code>`), or null for "All items". */
  readonly view = input<string | null>(null);
  /** The name of a saved search shown, once read. */
  readonly viewName = input('');
  /** "My items" needs a person who signed in. */
  readonly signedIn = input(false);

  protected readonly names = VIEW_NAMES;
  protected readonly prefix = SAVED_VIEW;
  protected readonly shown = computed(() => this.view() ?? 'all');
  protected readonly builtIns = computed<BuiltInView[]>(() => (this.signedIn() ? ['all', 'mine', 'changed'] : ['all', 'changed']));
  protected readonly savedCode = computed(() => {
    const v = this.shown();
    return v.startsWith(SAVED_VIEW) ? v.slice(SAVED_VIEW.length) : null;
  });
  protected readonly name = computed(() => {
    const v = this.shown();
    if (Object.hasOwn(VIEW_NAMES, v)) {
      return VIEW_NAMES[v as BuiltInView];
    }
    return this.viewName() || this.saved().find((q) => SAVED_VIEW + q.code === v)?.name || 'A saved search';
  });
  /** The starred searches first (in the order of the list), then those shared with the person. */
  protected readonly saved = signal<SavedQuery[]>([]);

  constructor() {
    // The list runs its views with the code of this chunk: it stays out of the first download.
    inject(VIEW_HOST, { optional: true })?.useRunner(runView);
    inject(SavedQueriesApi)
      .list()
      .then(
        (list) => {
          const starred = list.items.filter((q) => q.favourite);
          const shared = list.items.filter((q) => !q.favourite && !q.mine);
          this.saved.set([...starred, ...shared].slice(0, SHOWN));
        },
        () => undefined,
      );
  }
}
