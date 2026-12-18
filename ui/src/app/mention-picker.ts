import { ChangeDetectionStrategy, Component, DestroyRef, OnInit, computed, inject, input, signal } from '@angular/core';
import { PersonSummary } from './api';
import { ApiService } from './api.service';
import { debounced } from './ui/later';

/** The most people suggested at a time. */
export const MAX_MENTIONS = 8;
/** The wait after the last key before the people are asked for, in milliseconds. */
const WAIT_MS = 200;

/** A user name a mention can name: the name part of `MENTION` of mentions.ts, whole. */
const NAME = /^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,198}[A-Za-z0-9_])?$/;
/** The `@` being typed just before the caret, and the start of a name after it (maybe empty). */
const TYPING = /(?:^|[^A-Za-z0-9_.@/-])@([A-Za-z0-9._-]{0,200})$/;

/** May `@username` name this person in a note? Only a user name of the form of a mention. */
export function mentionable(username: string | null | undefined): username is string {
  return !!username && NAME.test(username);
}

/** The mention being typed before `caret`: where its `@` is and the words after it; null when none is. */
export function mentionQuery(text: string, caret: number): { start: number; query: string } | null {
  const m = TYPING.exec(text.slice(0, caret));
  if (!m) {
    return null;
  }
  return { start: caret - m[1].length - 1, query: m[1] };
}

/** The text with `@username ` in place of the mention typed from `start` to `caret`, and the caret after it. */
export function insertMention(text: string, start: number, caret: number, username: string): { text: string; caret: number } {
  const put = `@${username} `;
  const rest = text.slice(caret).replace(/^[A-Za-z0-9._-]*/, '').replace(/^ /, '');
  return { text: text.slice(0, start) + put + rest, caret: start + put.length };
}

let next = 0;

/**
 * The person picker of the note editor (ADR 0075): when `@` is typed in the text, the people found by the person search
 * that the caller may use (`GET /people?with_username=true`) are suggested under the field. Down and Up move in the
 * list (the focus stays in the field, `aria-activedescendant`), Enter or Tab inserts `@username `, Escape closes the
 * list. A click on a person inserts it too. A polite live region says how many were found. The note editor is in a
 * lazy chunk, and so is this.
 *
 * `<textarea #nb ...></textarea> <app-mention-picker [field]="nb" />`
 */
@Component({
  selector: 'app-mention-picker',
  changeDetection: ChangeDetectionStrategy.OnPush,
  // The focus stays in the field (the list is never focused): a press on the list must not take it away.
  host: { '(mousedown)': '$event.preventDefault()', '(click)': 'pick($event)' },
  styles: `
    :host { display: block; }
    :host .c-mention__list { margin: var(--space-1) 0 0; padding: var(--space-1); list-style: none; max-height: 280px; overflow-y: auto; background: var(--bg-raised); border: var(--stroke-1) solid var(--border); border-radius: var(--radius-lg); box-shadow: var(--shadow-1); }
    :host .c-mention__list[hidden] { display: none; }
    :host .c-mention__option { display: flex; align-items: baseline; gap: var(--space-2); min-height: var(--control-md); padding: 6px var(--space-2); border-radius: var(--radius-md); cursor: pointer; }
    :host .c-mention__option:hover { background: var(--bg-hover); }
    :host .c-mention__option[aria-selected='true'] { background: var(--accent-soft); color: var(--text-strong); box-shadow: inset var(--stroke-2) 0 0 var(--accent); }
    :host .c-mention__user { color: var(--text-muted); }
  `,
  template: `
    <ul class="c-mention__list" role="listbox" [id]="listId" aria-label="People to mention" [hidden]="!open()">
      @for (p of people(); track p.id; let i = $index) {
        <li class="c-mention__option" role="option" [id]="listId + '-' + i" [attr.aria-selected]="i === active()" [attr.data-index]="i">
          <span>{{ p.name }}</span><span class="u-sr-only">, </span><span class="c-mention__user">@{{ p.username }}</span>
          @if (p.organization) {
            <span class="u-sr-only">, </span><span class="c-mention__user">{{ p.organization.name }}</span>
          }
        </li>
      }
    </ul>
    <div class="u-sr-only" aria-live="polite">{{ said() }}</div>
  `,
})
export class MentionPicker implements OnInit {
  /** The text field of the note. */
  readonly field = input.required<HTMLTextAreaElement>();

  protected readonly listId = `c-mention-${++next}`;
  protected readonly people = signal<readonly (PersonSummary & { username: string })[]>([]);
  protected readonly active = signal(-1);
  protected readonly open = computed(() => this.people().length > 0 && this.shown());
  private readonly shown = signal(false);
  protected readonly said = signal('');

  private readonly api = inject(ApiService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly typing = debounced(WAIT_MS);
  /** The number of the last request: an older answer that comes late is dropped. */
  private asked = 0;
  /** Where the `@` of the mention being typed is. */
  private start = -1;

  ngOnInit(): void {
    const field = this.field();
    field.setAttribute('aria-autocomplete', 'list');
    field.setAttribute('aria-controls', this.listId);
    const onInput = () => this.schedule();
    const onKey = (e: KeyboardEvent) => this.key(e);
    const onBlur = () => this.close();
    field.addEventListener('input', onInput);
    field.addEventListener('keydown', onKey);
    field.addEventListener('blur', onBlur);
    this.destroyRef.onDestroy(() => {
      field.removeEventListener('input', onInput);
      field.removeEventListener('keydown', onKey);
      field.removeEventListener('blur', onBlur);
      for (const name of ['aria-autocomplete', 'aria-controls', 'aria-activedescendant']) {
        field.removeAttribute(name);
      }
    });
  }

  private key(e: KeyboardEvent): void {
    if (!this.open()) {
      return;
    }
    const count = this.people().length;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const at = this.active();
      this.move(e.key === 'ArrowDown' ? (at + 1) % count : at <= 0 ? count - 1 : at - 1);
    } else if ((e.key === 'Enter' || e.key === 'Tab') && this.active() >= 0 && !e.shiftKey) {
      e.preventDefault();
      this.choose(this.people()[this.active()]);
    } else if (e.key === 'Escape') {
      // Only the list closes, not the form or the dialog around the field.
      e.preventDefault();
      e.stopPropagation();
      this.forget();
      this.close();
    }
  }

  /** A click on a person inserts them. */
  protected pick(e: Event): void {
    const option = (e.target as Element).closest<HTMLElement>('[role="option"]');
    const p = option ? this.people()[Number(option.dataset['index'])] : undefined;
    if (p) {
      this.choose(p);
    }
  }

  private choose(p: PersonSummary & { username: string }): void {
    const field = this.field();
    const caret = field.selectionStart ?? field.value.length;
    if (this.start < 0) {
      return;
    }
    const done = insertMention(field.value, this.start, caret, p.username);
    this.forget();
    this.close();
    field.value = done.text;
    field.setSelectionRange(done.caret, done.caret);
    // The note keeps its text in a signal, from the input event of the field.
    field.dispatchEvent(new Event('input', { bubbles: true }));
    this.said.set(`${p.name} mentioned`);
  }

  private schedule(): void {
    this.typing.cancel();
    const field = this.field();
    const typed = mentionQuery(field.value, field.selectionStart ?? field.value.length);
    if (!typed) {
      this.forget();
      this.close();
      return;
    }
    this.start = typed.start;
    this.typing.run(() => void this.lookUp(typed.query));
  }

  private async lookUp(words: string): Promise<void> {
    const ticket = ++this.asked;
    let found: PersonSummary[];
    try {
      found = (await this.api.listPeople({ q: words || undefined, with_username: true, limit: MAX_MENTIONS })).items;
    } catch {
      found = [];
    }
    if (ticket !== this.asked) {
      return;
    }
    const people = found.filter((p): p is PersonSummary & { username: string } => mentionable(p.username));
    this.people.set(people);
    this.move(people.length > 0 ? 0 : -1);
    const focused = this.field().ownerDocument.activeElement === this.field();
    this.shown.set(focused);
    if (focused) {
      this.said.set(
        people.length === 0
          ? 'Nobody found to mention'
          : `${people.length} ${people.length === 1 ? 'person' : 'people'} found. Up and down to choose, Enter to mention.`,
      );
    }
  }

  private move(index: number): void {
    this.active.set(index);
    if (index >= 0) {
      this.field().setAttribute('aria-activedescendant', `${this.listId}-${index}`);
      this.field().ownerDocument.getElementById(`${this.listId}-${index}`)?.scrollIntoView?.({ block: 'nearest' });
    } else {
      this.field().removeAttribute('aria-activedescendant');
    }
  }

  /** An answer still on its way must not open the list again. */
  private forget(): void {
    this.typing.cancel();
    this.asked++;
    this.start = -1;
  }

  private close(): void {
    this.shown.set(false);
    this.people.set([]);
    this.move(-1);
  }
}
