import { DatePipe } from '@angular/common';
import { Component, effect, inject, input, signal, untracked, viewChild } from '@angular/core';
import { Note, NotePage } from './api';
import { ApiError } from './api.service';
import { Auth } from './auth';
import { Author } from './author';
import { CollabApi } from './collab-api';
import { errorText } from './format';
import { Markdown } from './markdown';
import { partySaveError } from './party';
import { Dialog } from './ui/dialog';
import { Field, FieldControl } from './ui/field';
import { focusWhenDrawn } from './ui/later';
import { OpenForm } from './ui/open-form';

/** The notes asked at a time; "Show older notes" asks as many more. */
export const NOTES_PAGE = 50;

/** The line of a removed note: who removed it and when, never its text. */
export function removedText(note: Note, date: (at: string) => string): string {
  return `Note removed by ${note.removed_by ?? 'someone'} on ${note.removed_at ? date(note.removed_at) : 'an unknown date'}.`;
}

/**
 * The "Notes" section of the item page (roadmap 7.1, ADR 0067): a case log of the item, newest first. Every person
 * who may read the item and has it in their scope may add a note, also the read-only roles; the server says so
 * (`may_add`). A note is never changed: its author or an administrator removes it, and a removed note shows who
 * removed it and when, without its text. Notes are Markdown, drawn by `app-markdown` (no HTML). The item page loads
 * this file on first view (`@defer`), so the first download does not grow.
 */
@Component({
  selector: 'app-ci-notes',
  imports: [DatePipe, Dialog, Field, FieldControl, Markdown, OpenForm],
  styles: `
    :host .c-notes { list-style: none; margin: 0; padding: 0; display: grid; gap: var(--space-4); }
    :host .c-notes__item { border-left: 2px solid var(--border); padding-left: var(--space-3); }
    :host .c-notes__meta { margin: 0; color: var(--text-muted); }
  `,
  template: `
    <h2>Notes</h2>
    @if (loadError(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (page(); as p) {
      @if (p.may_add) {
        <app-open-form label="Add a note" buttonId="note-add-open">
          <ng-template>
            <form class="edit" (submit)="add($event)" novalidate aria-labelledby="note-add-title">
              <h3 id="note-add-title">Add a note</h3>
              <div appField label="Note" for="note-body" hint="Markdown: **bold**, lists and links. Everyone who reads this item reads it."
                [error]="addError()" errorId="note-body-err">
                <textarea id="note-body" appControl #nb rows="4" maxlength="20000" [value]="body()" (input)="body.set(nb.value)"></textarea>
              </div>
              @if (auth.mode() === 'open') {
                <div appField label="Your name" [optional]="true" for="note-author">
                  <input id="note-author" appControl #na autocomplete="name" [value]="author()" (input)="author.set(na.value)" />
                </div>
              }
              <div class="actions">
                <button type="submit" class="primary" [disabled]="busy()">Add note</button>
                <button type="button" (click)="cancelAdd()">Cancel</button>
              </div>
            </form>
          </ng-template>
        </app-open-form>
      }
      @if (p.items.length === 0) {
        <p class="muted" id="notes-none">No notes yet.</p>
      } @else {
        <ol class="c-notes" id="notes-list" aria-label="Notes, newest first">
          @for (n of p.items; track n.id) {
            <li class="c-notes__item">
              <p class="c-notes__meta">{{ n.author }} · {{ n.created_at | date: 'yyyy-MM-dd HH:mm' }}</p>
              @if (n.removed) {
                <p class="muted">{{ removedText(n) }}</p>
              } @else {
                <app-markdown [text]="n.body ?? ''" />
              }
              @if (n.may_remove) {
                @if (removing() === n.id) {
                  <dialog appDialog [labelledby]="'note-remove-' + n.id" (cancelled)="removing.set(null)">
                    <form class="edit confirm" (submit)="remove($event, n)" novalidate [attr.aria-labelledby]="'note-remove-' + n.id">
                      <h3 [id]="'note-remove-' + n.id" tabindex="-1">Remove this note?</h3>
                      <p>Its text is erased for good. Who wrote it and when stay.</p>
                      @if (removeError(); as message) {
                        <p class="message error" role="alert">{{ message }}</p>
                      }
                      <div class="actions">
                        <button type="submit" class="danger" [disabled]="busy()">Remove</button>
                        <button type="button" (click)="removing.set(null)">Cancel</button>
                      </div>
                    </form>
                  </dialog>
                } @else {
                  <button type="button" class="link" [id]="'remove-note-' + n.id" (click)="askRemove(n.id)"
                    [attr.aria-label]="'Remove the note of ' + n.author + ' of ' + (n.created_at | date: 'yyyy-MM-dd HH:mm')">Remove</button>
                }
              }
            </li>
          }
        </ol>
        @if (p.items.length < p.total) {
          <p class="actions"><button type="button" id="notes-older" (click)="older()">Show older notes</button></p>
        }
      }
    } @else {
      <p class="message" role="status">Loading…</p>
    }
  `,
})
export class CiNotes {
  readonly ciId = input.required<string>();
  private readonly adder = viewChild(OpenForm);
  private readonly collab = inject(CollabApi);
  private readonly writer = inject(Author);
  protected readonly auth = inject(Auth);
  private readonly dates = new DatePipe('en-US');

  protected readonly page = signal<NotePage | null>(null);
  protected readonly loadError = signal<string | null>(null);
  protected readonly addError = signal<string | null>(null);
  protected readonly removeError = signal<string | null>(null);
  protected readonly removing = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly body = signal('');
  protected readonly author = signal(this.writer.name());
  /** The notes shown: one page, then one more for each "Show older notes". */
  private readonly shown = signal(NOTES_PAGE);
  /** The number of the last query asked: an answer for another item, or an older one, is dropped. */
  private asked = 0;

  constructor() {
    effect(() => {
      const id = this.ciId();
      untracked(() => {
        this.page.set(null);
        this.shown.set(NOTES_PAGE);
        void this.load(id);
      });
    });
  }

  protected removedText(note: Note): string {
    return removedText(note, (at) => this.dates.transform(at, 'yyyy-MM-dd HH:mm') ?? at);
  }

  protected older(): void {
    this.shown.update((n) => n + NOTES_PAGE);
    void this.load(this.ciId());
  }

  protected askRemove(id: string): void {
    this.removing.set(id);
    this.removeError.set(null);
    focusWhenDrawn(`note-remove-${id}`);
  }

  private change() {
    this.writer.remember(this.author());
    return { actor: this.author() };
  }

  protected async add(event: Event): Promise<void> {
    event.preventDefault();
    const text = this.body();
    if (!text.trim()) {
      this.addError.set('Write the note first.');
      return;
    }
    if (await this.run(this.addError, 'The note', () => this.collab.addNote(this.ciId(), text, this.change()))) {
      this.body.set('');
      this.adder()?.close();
    }
  }

  protected cancelAdd(): void {
    this.addError.set(null);
    this.adder()?.close();
  }

  protected async remove(event: Event, note: Note): Promise<void> {
    event.preventDefault();
    if (await this.run(this.removeError, 'The removal', () => this.collab.removeNote(note.id, this.change()))) {
      this.removing.set(null);
      focusWhenDrawn('note-add-open');
    }
  }

  private async run(error: typeof this.addError, what: string, action: () => Promise<unknown>): Promise<boolean> {
    if (this.busy()) {
      return false;
    }
    this.busy.set(true);
    error.set(null);
    try {
      await action();
      await this.load(this.ciId());
      return true;
    } catch (e) {
      error.set(partySaveError(e, what, ''));
      return false;
    } finally {
      this.busy.set(false);
    }
  }

  private async load(id: string): Promise<void> {
    const asked = ++this.asked;
    try {
      const found = await this.collab.notes(id, this.shown());
      if (asked === this.asked) {
        this.page.set(found);
        this.loadError.set(null);
      }
    } catch (e) {
      if (asked === this.asked) {
        this.page.set(null);
        this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'The notes'));
      }
    }
  }
}
