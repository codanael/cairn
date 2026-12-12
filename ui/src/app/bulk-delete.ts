import { Component, inject, signal } from '@angular/core';
import { Location } from '@angular/common';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { DeletePreview, SearchQuery } from './api';
import { ApiError } from './api.service';
import { Author } from './author';
import { BULK_MAX, BULK_STATE, BulkApi, BulkTarget } from './bulk-api';
import { ChangeFields } from './change-fields';
import { DeleteSummary, itemCount } from './delete-preview';
import { QUERY_PARAM, fromAddress, toAddress } from './search-query';

/** The ids of a text: every UUID in it, each once, in their order. */
export function idsOf(text: string): string[] {
  const found = text.toLowerCase().match(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/g) ?? [];
  return [...new Set(found)];
}

/** The items chosen on the search page, from the history state of the page, or null. */
export function chosenOf(state: unknown): BulkTarget | null {
  if (typeof state !== 'object' || state === null || !(BULK_STATE in state)) {
    return null;
  }
  const value: unknown = (state as Record<string, unknown>)[BULK_STATE];
  if (typeof value !== 'object' || value === null) {
    return null;
  }
  if ('ids' in value && Array.isArray(value.ids) && value.ids.every((x) => typeof x === 'string') && value.ids.length > 0) {
    return { ids: value.ids as string[] };
  }
  if ('query' in value && typeof value.query === 'object' && value.query !== null) {
    return { query: value.query as SearchQuery };
  }
  return null;
}

/** The words of an error of the preview or of the delete. */
export function bulkErrorText(status: number | null, detail: string, what: 'preview' | 'delete'): string {
  if (status === null) {
    return 'The server cannot be reached. Nothing was deleted.';
  }
  if (status === 409) {
    return 'The items changed since the preview. Nothing was deleted. Look at the preview again.';
  }
  if (status === 403) {
    return `Nothing was deleted: ${detail || 'you may not delete one of the items'}.`;
  }
  if (status === 422 && detail) {
    return what === 'preview' ? `These items cannot be deleted together: ${detail}.` : `Nothing was deleted: ${detail}.`;
  }
  if (status === 503) {
    return 'The preview takes too long. Add a class or a condition to the search.';
  }
  return `The ${what} failed: the server answered with an error (${status}).`;
}

type Step = 'choose' | 'preview' | 'confirm' | 'done';

/**
 * Delete many items at once (`/bulk/delete`, roadmap 6.7, ADR 0060), in three steps: the items (the ticked rows or every
 * result of the search page, or ids pasted here), the preview of what the delete does, and the confirmation with a
 * reason. All or nothing, in one change set; each item can be restored from "Deleted items".
 */
@Component({
  selector: 'app-bulk-delete',
  imports: [RouterLink, ChangeFields, DeleteSummary],
  styles: `
    textarea { width: 100%; max-width: 40rem; font-family: inherit; }
    ol.steps { display: flex; gap: 1.5rem; list-style: none; padding: 0; margin: 0 0 1rem; }
    ol.steps li[aria-current='step'] { font-weight: 600; }
    ul.compact { margin: 0.25rem 0 0.5rem; }
  `,
  template: `
    <p><a routerLink="/search">← Search</a></p>
    <h1>Delete items</h1>
    <ol class="steps" aria-label="Steps">
      <li [attr.aria-current]="step() === 'choose' ? 'step' : null">1. Items</li>
      <li [attr.aria-current]="step() === 'preview' ? 'step' : null">2. Preview</li>
      <li [attr.aria-current]="step() === 'confirm' || step() === 'done' ? 'step' : null">3. Delete</li>
    </ol>

    @switch (step()) {
      @case ('choose') {
        <form (submit)="$event.preventDefault(); showPreview()" aria-labelledby="bulk-choose">
          <h2 id="bulk-choose" tabindex="-1">Which items</h2>
          @if (chosen(); as c) {
            @if ('ids' in c) {
              <p id="bulk-chosen">The {{ itemCount(c.ids.length) }} you ticked on the search page.</p>
            } @else {
              <p id="bulk-chosen">Every result of <a routerLink="/search" [queryParams]="searchParams(c.query)">your search</a>, {{ max }} at most.</p>
            }
            <p><button type="button" class="link" (click)="chosen.set(null)">Paste ids instead</button></p>
          } @else {
            <div class="field">
              <label for="bulk-ids">Ids of the items, one per line</label>
              <textarea id="bulk-ids" rows="8" #ids [value]="pasted()" (input)="pasted.set(ids.value)" aria-describedby="bulk-ids-hint"></textarea>
              <p class="muted" id="bulk-ids-hint">To delete the results of a search, tick them on the <a routerLink="/search">search page</a>. {{ max }} items at most.</p>
            </div>
          }
          @if (error(); as e) {
            <p class="message error" role="alert">{{ e }}</p>
          }
          <p class="actions"><button type="submit" class="primary" [disabled]="busy()">Preview</button></p>
        </form>
      }
      @case ('preview') {
        @if (preview(); as p) {
          <section aria-labelledby="bulk-preview">
            <h2 id="bulk-preview" tabindex="-1">What the delete does</h2>
            @if (error(); as e) {
              <p class="message error" role="alert">{{ e }}</p>
            }
            <p id="bulk-count">{{ p.count === 0 ? 'No item to delete.' : itemCount(p.count) + ' will be deleted.' }}</p>
            @if (p.missing_count > 0) {
              <p class="muted" id="bulk-missing">{{ itemCount(p.missing_count) }} of the list {{ p.missing_count === 1 ? 'is' : 'are' }} already deleted, or not found.</p>
            }
            @if (p.classes.length > 0) {
              <ul class="compact" aria-label="By class">
                @for (k of p.classes; track k.class) {
                  <li>{{ k.label }}: {{ k.count }}</li>
                }
              </ul>
            }
            @if (p.items.length > 0) {
              <h3>The items</h3>
              <ul class="compact" id="bulk-items">
                @for (x of p.items; track x.id) {
                  <li><a [routerLink]="['/cis', x.id]">{{ x.name }}</a></li>
                }
              </ul>
              @if (p.count > p.items.length) {
                <p class="muted">And {{ p.count - p.items.length }} more.</p>
              }
            }
            @if (p.count > 0) {
              <app-delete-summary [preview]="p" />
            }
            <p class="actions">
              <button type="button" class="primary" [disabled]="p.count === 0 || p.refused_count > 0" (click)="toConfirm()">Continue</button>
              <button type="button" (click)="back()">Back</button>
            </p>
          </section>
        }
      }
      @case ('confirm') {
        @if (preview(); as p) {
          <form class="edit confirm" (submit)="remove($event, p)" novalidate aria-labelledby="bulk-confirm">
            <h2 id="bulk-confirm" tabindex="-1">Delete {{ itemCount(p.count) }}?</h2>
            <p>The items and their relationships are no longer shown. Their history is kept, and each can be restored from Deleted items.</p>
            @if (error(); as e) {
              <p class="message error" role="alert">{{ e }}</p>
            }
            <app-change-fields prefix="bulk" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" [reasonRequired]="true" [reasonError]="reasonError()" />
            <div class="actions">
              <button type="submit" class="danger" [disabled]="busy()" id="bulk-delete">Delete {{ itemCount(p.count) }}</button>
              <button type="button" (click)="backToPreview()">Back</button>
            </div>
          </form>
        }
      }
      @case ('done') {
        <div class="message" role="status" id="bulk-done">
          <p>{{ itemCount(deleted()) }} deleted.</p>
        </div>
        <p><a routerLink="/deleted">Deleted items</a> · <a routerLink="/search">Search</a></p>
      }
    }
  `,
})
export class BulkDelete {
  private readonly api = inject(BulkApi);
  private readonly route = inject(ActivatedRoute);
  private readonly writer = inject(Author);

  protected readonly max = BULK_MAX.toLocaleString('en');
  protected readonly itemCount = itemCount;
  protected readonly step = signal<Step>('choose');
  /** The items chosen on the search page; null: the ids pasted here. */
  protected readonly chosen = signal<BulkTarget | null>(null);
  protected readonly pasted = signal('');
  protected readonly preview = signal<DeletePreview | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly reasonError = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly deleted = signal(0);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  /** The items of the preview: the same are deleted. */
  private target: BulkTarget | null = null;

  constructor() {
    // The items come with the navigation from the search page, and stay in the history state after a reload.
    const navigation = inject(Router).currentNavigation();
    let chosen = chosenOf(navigation?.extras.state) ?? chosenOf(inject(Location).getState());
    if (!chosen) {
      try {
        const query = fromAddress(this.route.snapshot.queryParamMap.get(QUERY_PARAM));
        chosen = query ? { query } : null;
      } catch {
        chosen = null;
      }
    }
    this.chosen.set(chosen);
  }

  protected searchParams(query: SearchQuery): Record<string, string> {
    return { [QUERY_PARAM]: toAddress(query) };
  }

  protected async showPreview(): Promise<void> {
    const chosen = this.chosen();
    let target: BulkTarget;
    if (chosen) {
      if ('ids' in chosen && chosen.ids.length > BULK_MAX) {
        this.error.set(`At most ${this.max} items at a time: you ticked ${chosen.ids.length.toLocaleString('en')}.`);
        return;
      }
      target = chosen;
    } else {
      const ids = idsOf(this.pasted());
      if (ids.length === 0) {
        this.error.set('Paste the ids of the items to delete.');
        return;
      }
      if (ids.length > BULK_MAX) {
        this.error.set(`At most ${this.max} items at a time: the list has ${ids.length.toLocaleString('en')}.`);
        return;
      }
      target = { ids };
    }
    await this.load(target);
  }

  private async load(target: BulkTarget): Promise<void> {
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.error.set(null);
    try {
      const preview = await this.api.preview(target);
      this.target = target;
      this.preview.set(preview);
      this.step.set('preview');
      focusSoon('bulk-preview');
    } catch (e) {
      this.step.set('choose');
      this.error.set(bulkErrorText(e instanceof ApiError ? e.status : null, e instanceof ApiError ? e.message : '', 'preview'));
    } finally {
      this.busy.set(false);
    }
  }

  protected back(): void {
    this.step.set('choose');
    this.error.set(null);
    focusSoon('bulk-choose');
  }

  protected toConfirm(): void {
    this.error.set(null);
    this.reasonError.set(null);
    this.step.set('confirm');
    focusSoon('bulk-confirm');
  }

  protected backToPreview(): void {
    this.step.set('preview');
    focusSoon('bulk-preview');
  }

  protected async remove(event: Event, preview: DeletePreview): Promise<void> {
    event.preventDefault();
    if (this.busy() || !this.target) {
      return;
    }
    if (!this.reason().trim()) {
      this.reasonError.set('Say why these items are deleted.');
      focusSoon('bulk-reason');
      return;
    }
    this.reasonError.set(null);
    this.busy.set(true);
    this.error.set(null);
    this.writer.remember(this.author());
    try {
      const done = await this.api.apply(this.target, preview, { actor: this.author(), reason: this.reason(), ticket: this.ticket() });
      this.deleted.set(done.deleted);
      this.step.set('done');
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      if (status === 409) {
        // The items changed: show the new preview, with the reason kept.
        this.busy.set(false);
        await this.load(this.target);
        this.error.set(bulkErrorText(409, '', 'delete'));
        return;
      }
      this.error.set(bulkErrorText(status, e instanceof ApiError ? e.message : '', 'delete'));
    } finally {
      this.busy.set(false);
    }
  }
}

function focusSoon(id: string): void {
  setTimeout(() => document.getElementById(id)?.focus());
}
