import { ChangeDetectionStrategy, Component, DestroyRef, OnInit, ViewEncapsulation, inject, input, signal } from '@angular/core';
import { NavigationStart, Router } from '@angular/router';
import { ApiService } from '../api.service';
import { words as classWords } from '../format';

/** One suggestion: an item found by its name. */
export interface Suggestion {
  readonly id: string;
  readonly name: string;
  readonly cls: string;
}

/** The most suggestions shown under the field. */
export const MAX_SUGGESTIONS = 8;
/** The wait after the last key before the items are asked for, in milliseconds. */
const WAIT_MS = 200;

let next = 0;

/**
 * Suggestions under "Find an item" (WAI-ARIA APG, combobox with a listbox popup): items found by their name, from the
 * item list API. The top bar draws the field; this component is loaded in a `@defer` block on the first click or key
 * in it, so it stays out of the first download. It then turns the field into a combobox.
 *
 * Keyboard: Down and Up move in the list (the focus stays in the field), Enter opens the chosen item, Escape closes
 * the list. Enter with no chosen suggestion is left to the top bar: it opens the item list searched everywhere.
 *
 * `@defer (on interaction(find)) { <app-combobox [input]="find" /> }`
 */
@Component({
  selector: 'app-combobox',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  // The focus stays in the field (the list is never focused): a press on the list must not take it away.
  host: { '(mousedown)': '$event.preventDefault()', '(click)': 'pick($event)' },
  template: `
    <ul class="c-combobox__list" role="listbox" [id]="listId" aria-label="Items" [hidden]="!open()">
      @for (s of options(); track s.id; let i = $index) {
        <li class="c-combobox__option" role="option" [id]="listId + '-' + i" [attr.aria-selected]="i === active()" [attr.data-index]="i">
          <span class="c-combobox__name">{{ s.name }}</span><span class="u-sr-only">, </span><span class="c-combobox__class">{{ s.cls }}</span>
        </li>
      }
    </ul>
    <!-- The number of suggestions, read out by a screen reader (no role=status: the shell keeps none on the page). -->
    <div class="u-sr-only" aria-live="polite">{{ said() }}</div>
  `,
  styles: `
    app-combobox { position: absolute; top: calc(100% + 4px); left: 0; right: 0; z-index: var(--z-dropdown); }
    .c-combobox__list { margin: 0; padding: var(--space-1); list-style: none; max-height: 320px; overflow-y: auto; background: var(--bg-raised); border: var(--stroke-1) solid var(--border); border-radius: var(--radius-lg); box-shadow: var(--shadow-1); }
    .c-combobox__list[hidden] { display: none; }
    .c-combobox__option { display: flex; align-items: baseline; gap: var(--space-2); min-height: var(--control-md); padding: 6px var(--space-2); border-radius: var(--radius-md); color: var(--text); cursor: pointer; }
    .c-combobox__option:hover { background: var(--bg-hover); }
    .c-combobox__option[aria-selected='true'] { background: var(--accent-soft); color: var(--text-strong); box-shadow: inset var(--stroke-2) 0 0 var(--accent); }
    .c-combobox__name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .c-combobox__class { margin-left: auto; flex: none; color: var(--text-muted); font-size: 12px; }
    @media print { app-combobox { display: none; } }
  `,
})
export class Combobox implements OnInit {
  /** The text field of "Find an item". */
  readonly input = input.required<HTMLInputElement>();

  protected readonly listId = `c-combobox-${++next}`;
  protected readonly options = signal<readonly Suggestion[]>([]);
  protected readonly active = signal(-1);
  protected readonly open = signal(false);
  /** What the live region says about the last answer; empty once the list closes. */
  protected readonly said = signal('');

  private readonly api = inject(ApiService);
  private readonly router = inject(Router);
  private readonly destroyRef = inject(DestroyRef);
  private timer: ReturnType<typeof setTimeout> | undefined;
  /** The number of the last request: an older answer that comes late is dropped. */
  private asked = 0;

  ngOnInit(): void {
    const field = this.input();
    field.setAttribute('role', 'combobox');
    field.setAttribute('aria-autocomplete', 'list');
    field.setAttribute('aria-controls', this.listId);
    field.setAttribute('aria-expanded', 'false');
    const onInput = () => this.schedule();
    // Capture: at the field, this runs before the Enter of the top bar, which then does not open the item list.
    const onKey = (e: KeyboardEvent) => this.key(e);
    const onBlur = () => this.close();
    field.addEventListener('input', onInput);
    field.addEventListener('keydown', onKey, true);
    field.addEventListener('blur', onBlur);
    const sub = this.router.events.subscribe((e) => {
      if (e instanceof NavigationStart) {
        this.forget();
        this.close();
      }
    });
    this.destroyRef.onDestroy(() => {
      clearTimeout(this.timer);
      sub.unsubscribe();
      field.removeEventListener('input', onInput);
      field.removeEventListener('keydown', onKey, true);
      field.removeEventListener('blur', onBlur);
      for (const name of ['role', 'aria-autocomplete', 'aria-controls', 'aria-expanded', 'aria-activedescendant']) {
        field.removeAttribute(name);
      }
    });
    // The key that loaded this component may have typed a letter already.
    if (field.value.trim()) {
      this.schedule();
    }
  }

  private key(e: KeyboardEvent): void {
    const count = this.options().length;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      if (count === 0) {
        return;
      }
      e.preventDefault();
      if (!this.open()) {
        this.show(true);
        this.move(e.key === 'ArrowDown' ? 0 : count - 1);
        return;
      }
      const at = this.active();
      this.move(e.key === 'ArrowDown' ? (at + 1) % count : at <= 0 ? count - 1 : at - 1);
    } else if (e.key === 'Enter' && this.open() && this.active() >= 0) {
      e.preventDefault();
      e.stopImmediatePropagation();
      this.choose(this.options()[this.active()]);
    } else if (e.key === 'Escape') {
      // An answer still on its way must not open the list again.
      this.forget();
      if (this.open()) {
        e.preventDefault();
        e.stopPropagation();
        this.close();
      }
    }
  }

  /** A click on a suggestion opens its item. */
  protected pick(e: Event): void {
    const option = (e.target as Element).closest<HTMLElement>('[role="option"]');
    const s = option ? this.options()[Number(option.dataset['index'])] : undefined;
    if (s) {
      this.choose(s);
    }
  }

  private choose(s: Suggestion): void {
    const field = this.input();
    field.value = '';
    this.options.set([]);
    this.close();
    void this.router.navigate(['/cis', s.id]);
  }

  private schedule(): void {
    clearTimeout(this.timer);
    const words = this.input().value.trim();
    if (!words) {
      this.forget();
      this.options.set([]);
      this.close();
      return;
    }
    this.timer = setTimeout(() => void this.lookUp(words), WAIT_MS);
  }

  private async lookUp(words: string): Promise<void> {
    const ticket = ++this.asked;
    let found: readonly Suggestion[];
    try {
      const page = await this.api.listCis({ q: words, limit: MAX_SUGGESTIONS });
      found = page.items.map((ci) => ({ id: ci.id, name: ci.name, cls: classWords(ci.class) }));
    } catch {
      found = []; // No suggestion: Enter still opens the item list, which says what went wrong.
    }
    // A late answer, or one for words that are no longer in the field (Enter opened the item list meanwhile).
    if (ticket !== this.asked || this.input().value.trim() !== words) {
      return;
    }
    this.options.set(found);
    this.active.set(-1);
    this.input().removeAttribute('aria-activedescendant');
    const focused = this.input().ownerDocument.activeElement === this.input();
    this.show(found.length > 0 && focused);
    if (focused) {
      this.said.set(found.length === 0 ? 'No item has these words in its name' : `${found.length} ${found.length === 1 ? 'item' : 'items'} found`);
    }
  }

  /** Drops the request waiting for the end of typing and any answer still on its way. */
  private forget(): void {
    clearTimeout(this.timer);
    this.asked++;
  }

  private move(index: number): void {
    this.active.set(index);
    const id = `${this.listId}-${index}`;
    this.input().setAttribute('aria-activedescendant', id);
    // Once drawn: keep the chosen option in view.
    setTimeout(() => this.input().ownerDocument.getElementById(id)?.scrollIntoView?.({ block: 'nearest' }));
  }

  private show(on: boolean): void {
    this.open.set(on);
    this.input().setAttribute('aria-expanded', String(on));
  }

  private close(): void {
    this.said.set('');
    this.active.set(-1);
    this.input().removeAttribute('aria-activedescendant');
    this.show(false);
  }
}
