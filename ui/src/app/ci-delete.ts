import { Component, inject, input, output, signal } from '@angular/core';
import { Router } from '@angular/router';
import { Ci, CiRelationship } from './api';
import { ApiError, ApiService } from './api.service';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { CiDeletePreview } from './delete-preview';
import { saveErrorText } from './edit';
import { Dialog } from './ui/dialog';

/**
 * The dialog that deletes an item, with what the delete does (`app-ci-delete-preview`, its own chunk). Rarely used,
 * so the item page loads this file on first use (`@defer`): the first download does not grow. After the delete, the
 * list of items opens; `cancelled` takes the dialog away.
 */
@Component({
  selector: 'app-ci-delete',
  imports: [ChangeFields, CiDeletePreview, Dialog],
  template: `
    <dialog appDialog labelledby="del-title" (cancelled)="cancelled.emit()">
      <form class="edit confirm" (submit)="remove($event)" novalidate aria-labelledby="del-title">
        <h2 id="del-title" tabindex="-1">Delete {{ ci().name }}?</h2>
        <p>The item and its relationships are no longer shown. Their history is kept.</p>
        <!-- A chunk of its own: what the delete does, read when the user asks to delete. -->
        @defer (on immediate) {
          <app-ci-delete-preview [ciId]="ci().id" />
        }
        @if (error(); as message) {
          <p class="message error" role="alert">{{ message }}</p>
        }
        <app-change-fields prefix="d" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
        <div class="actions">
          <button type="submit" class="danger" [disabled]="busy()">Delete</button>
          <button type="button" (click)="cancelled.emit()">Cancel</button>
        </div>
      </form>
    </dialog>
  `,
})
export class CiDelete {
  readonly ci = input.required<Ci>();
  readonly cancelled = output<void>();

  private readonly api = inject(ApiService);
  private readonly router = inject(Router);
  private readonly writer = inject(Author);
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');

  protected async remove(event: Event): Promise<void> {
    event.preventDefault();
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.writer.remember(this.author());
    try {
      await this.api.deleteCi(this.ci().id, { actor: this.author(), reason: this.reason(), ticket: this.ticket() });
      await this.router.navigate(['/']);
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      this.error.set(saveErrorText(status, e instanceof ApiError ? e.message : '', 'The deletion'));
    } finally {
      this.busy.set(false);
    }
  }
}

/**
 * The dialog that removes one relationship of an item, asked from its "Remove" button. In the chunk of the delete
 * dialog: the item page loads it on first use (`@defer`), so the first download does not grow. `removed` after the
 * removal (the page reads its relationships again), `cancelled` takes the dialog away.
 */
@Component({
  selector: 'app-rel-remove',
  imports: [ChangeFields, Dialog],
  template: `
    <dialog appDialog [labelledby]="'unlink-' + rel().id" (cancelled)="cancelled.emit()">
      <form class="edit confirm" (submit)="remove($event)" novalidate [attr.aria-labelledby]="'unlink-' + rel().id">
        <h3 [id]="'unlink-' + rel().id" tabindex="-1">Remove "{{ title() }}"?</h3>
        @if (error(); as message) {
          <p class="message error" role="alert">{{ message }}</p>
        }
        <app-change-fields prefix="u" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
        <div class="actions">
          <button type="submit" class="danger" [disabled]="busy()">Remove</button>
          <button type="button" (click)="cancelled.emit()">Cancel</button>
        </div>
      </form>
    </dialog>
  `,
})
export class RelRemove {
  readonly rel = input.required<CiRelationship>();
  /** The relationship in words, e.g. `runs on srv-1`. */
  readonly title = input.required<string>();
  readonly removed = output<void>();
  readonly cancelled = output<void>();

  private readonly api = inject(ApiService);
  private readonly writer = inject(Author);
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');

  protected async remove(event: Event): Promise<void> {
    event.preventDefault();
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.error.set(null);
    this.writer.remember(this.author());
    try {
      await this.api.deleteRelationship(this.rel().id, { actor: this.author(), reason: this.reason(), ticket: this.ticket() });
      this.removed.emit();
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      this.error.set(saveErrorText(status, e instanceof ApiError ? e.message : '', 'The removal'));
    } finally {
      this.busy.set(false);
    }
  }
}
