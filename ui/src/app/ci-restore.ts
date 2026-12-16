import { Component, inject, input, output, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Ci, RestoreResult } from './api';
import { ApiError, ApiService } from './api.service';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { saveErrorText } from './edit';
import { words } from './format';
import { Dialog } from './ui/dialog';

/** Why a restore failed, in words: a value another item holds now, or a rule, or the rights (ADR 0027). */
export function restoreErrorText(status: number | null, detail: string): string {
  if (status === 409 && !detail.includes('already')) {
    return 'The item is not deleted any more. Open it again to see it.';
  }
  return saveErrorText(status, detail, 'The item').replace('could not be saved', 'could not be restored');
}

/**
 * Restore a deleted item (ADR 0027): the dialog that asks, then the answer, with the relationships the rules refuse
 * now. Rarely used, so the item page loads this file on first use (`@defer`): the first download does not grow.
 * The page shows it from "Restore" until another item is opened; `cancelled` takes it away.
 */
@Component({
  selector: 'app-ci-restore',
  imports: [RouterLink, ChangeFields, Dialog],
  template: `
    @if (result(); as r) {
      <div class="message" role="status" id="restore-result">
        <p>The item is restored.</p>
        @if (r.relationships_not_restored.length > 0) {
          <p>These relationships stay deleted for now; each can be restored later, once the reason is gone:</p>
          <ul>
            @for (n of r.relationships_not_restored; track n.id) {
              <li>{{ relTypeText(n.rel_type, n.direction) }} <a [routerLink]="['/cis', n.ci.id]">{{ n.ci.name }}</a>: {{ n.reason }}</li>
            }
          </ul>
        }
      </div>
    } @else {
      <dialog appDialog labelledby="restore-title" (cancelled)="cancelled.emit()">
        <form class="edit confirm" (submit)="restore($event)" novalidate aria-labelledby="restore-title">
          <h2 id="restore-title" tabindex="-1">Restore {{ ci().name }}?</h2>
          <p>The item comes back with the relationships deleted with it, when the rules still allow them.</p>
          @if (error(); as message) {
            <p class="message error" role="alert">{{ message }}</p>
          }
          <app-change-fields prefix="rs" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
          <div class="actions">
            <button type="submit" class="primary" [disabled]="busy()">Restore</button>
            <button type="button" (click)="cancelled.emit()">Cancel</button>
          </div>
        </form>
      </dialog>
    }
  `,
})
export class CiRestore {
  readonly ci = input.required<Ci>();
  /** The words of each relationship type and direction (`runs_on|outgoing` → `runs on`), as the relationship list. */
  readonly relLabels = input(new Map<string, string>());
  /** The item is restored: the page reads it again. */
  readonly restored = output<void>();
  readonly cancelled = output<void>();

  private readonly api = inject(ApiService);
  private readonly writer = inject(Author);
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);
  /** The answer of the restore, shown until another item is opened. */
  protected readonly result = signal<RestoreResult | null>(null);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');

  /** `runs_on`, `outgoing` → `runs on`; the other way → `hosts` (the words of the relationship list). */
  protected relTypeText(relType: string, direction: string): string {
    return this.relLabels().get(`${relType}|${direction}`) ?? words(relType).toLowerCase();
  }

  protected async restore(event: Event): Promise<void> {
    event.preventDefault();
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.error.set(null);
    this.writer.remember(this.author());
    try {
      this.result.set(await this.api.restoreCi(this.ci().id, { actor: this.author(), reason: this.reason(), ticket: this.ticket() }));
      this.restored.emit();
    } catch (e) {
      this.error.set(restoreErrorText(e instanceof ApiError ? e.status : null, e instanceof ApiError ? e.message : ''));
    } finally {
      this.busy.set(false);
    }
  }
}
