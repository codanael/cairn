import { Component, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { LookupList, LookupValue } from './api';
import { ApiError, Change, ApiService } from './api.service';
import { CatalogApi } from './catalog-api';
import { Author } from './author';
import { catalogSaveError } from './catalog';
import { ChangeFields } from './change-fields';
import { errorText } from './format';
import { Rights } from './rights';

/** The form open on the page: one at a time. */
type Editing =
  | { kind: 'none' }
  | { kind: 'new-list' }
  | { kind: 'add-value'; list: string }
  | { kind: 'edit-value'; list: string; value: LookupValue }
  | { kind: 'delete-list'; list: string };

/** A list code or a value code as the database checks it. */
const LIST_CODE = /^[a-z][a-z0-9_]*$/;
const VALUE_CODE = /^[a-z0-9][a-z0-9_.-]*$/;

/**
 * The lists of values that attributes of the type "Value from a list" use (`/lists`). Everyone may read them;
 * administrators add lists and values, change labels and order, and make a value inactive. A value is never deleted.
 */
@Component({
  selector: 'app-lookup-lists',
  imports: [RouterLink, ChangeFields],
  template: `
    <h1>Lists</h1>
    <p class="muted">
      The values that an attribute of the type "Value from a list" may take. A value that is no longer used is made
      inactive: it is not offered any more, and the items that have it keep it.
    </p>
    @if (done(); as message) {
      <p class="message" role="status">{{ message }}</p>
    }
    @if (rights.isAdmin() && editing().kind === 'none') {
      <div class="actions">
        <button type="button" id="new-list" (click)="open({ kind: 'new-list' })">Add a list</button>
      </div>
    }
    @if (editing().kind === 'new-list') {
      <form class="edit confirm" (submit)="createList($event)" novalidate aria-labelledby="new-list-title">
        <h2 id="new-list-title">New list</h2>
        @if (failure(); as message) {
          <p class="message error" role="alert">{{ message }}</p>
        }
        <div class="field">
          <label for="l-code">Code</label>
          <input id="l-code" #lc aria-required="true" aria-describedby="h-l-code" (input)="code.set(lc.value)" />
          <p class="muted hint" id="h-l-code">Lower-case letters, digits and _, starting with a letter. It cannot change later.</p>
        </div>
        <div class="field">
          <label for="l-label">Label</label>
          <input id="l-label" #ll aria-required="true" (input)="label.set(ll.value)" />
        </div>
        <div class="field">
          <label for="l-description">Description <span class="muted">(optional)</span></label>
          <input id="l-description" #ld (input)="description.set(ld.value)" />
        </div>
        <app-change-fields prefix="l" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
        <div class="actions">
          <button type="submit" class="primary" [disabled]="busy()">Add the list</button>
          <button type="button" (click)="close()">Cancel</button>
        </div>
      </form>
    }

    @if (error(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (lists(); as all) {
      @if (all.length === 0) {
        <p class="muted">There are no lists.</p>
      }
      @for (l of all; track l.code) {
        <section [attr.aria-labelledby]="'list-' + l.code">
          <h2 [id]="'list-' + l.code">{{ l.label }}</h2>
          <dl class="facts">
            <dt>Code</dt>
            <dd>{{ l.code }}</dd>
            @if (l.description) {
              <dt>Description</dt>
              <dd>{{ l.description }}</dd>
            }
            <dt>Used by</dt>
            <dd>
              @for (a of l.attributes; track a.class + a.code; let last = $last) {
                <a routerLink="/data-model" [queryParams]="{ class: a.class }">{{ a.label }}</a>{{ last && !l.rel_attributes?.length ? '' : ', ' }}
              }
              @for (a of l.rel_attributes ?? []; track a.rel_type + a.code; let last = $last) {
                <a routerLink="/data-model" fragment="rel-types">{{ a.label }} ({{ a.rel_type }})</a>{{ last ? '' : ', ' }}
              }
              @if (l.attributes.length === 0 && !l.rel_attributes?.length) {
                No attribute
              }
            </dd>
          </dl>
          @if (l.values.length === 0) {
            <p class="muted">This list has no values.</p>
          } @else {
            <table>
              <caption class="visually-hidden">Values of {{ l.label }}</caption>
              <thead>
                <tr>
                  <th scope="col">Label</th>
                  <th scope="col">Code</th>
                  <th scope="col">In use</th>
                  <th scope="col">Order</th>
                  @if (rights.isAdmin()) {
                    <th scope="col"><span class="visually-hidden">Actions</span></th>
                  }
                </tr>
              </thead>
              <tbody>
                @for (v of l.values; track v.code) {
                  <tr>
                    <th scope="row">{{ v.label }}</th>
                    <td>{{ v.code }}</td>
                    <td>{{ v.active ? 'Yes' : 'No (inactive)' }}</td>
                    <td>{{ v.sort_order }}</td>
                    @if (rights.isAdmin()) {
                      <td>
                        @if (editing().kind === 'none') {
                          <button type="button" class="link" (click)="openValue(l.code, v)" [attr.aria-label]="'Change ' + v.label">Change</button>
                        }
                      </td>
                    }
                  </tr>
                }
              </tbody>
            </table>
          }
          @if (rights.isAdmin()) {
            @switch (formFor(l.code)) {
              @case ('add-value') {
                <form class="edit confirm" (submit)="addValue($event, l.code)" novalidate [attr.aria-label]="'Add a value to ' + l.label">
                  @if (failure(); as message) {
                    <p class="message error" role="alert">{{ message }}</p>
                  }
                  <div class="field">
                    <label for="v-code">Code</label>
                    <input id="v-code" #vc aria-required="true" aria-describedby="h-v-code" (input)="code.set(vc.value)" />
                    <p class="muted hint" id="h-v-code">Lower-case letters, digits, _, . and -. It is what an item stores: it cannot change later.</p>
                  </div>
                  <div class="field">
                    <label for="v-label">Label</label>
                    <input id="v-label" #vl aria-required="true" (input)="label.set(vl.value)" />
                  </div>
                  <div class="field">
                    <label for="v-order">Order <span class="muted">(optional)</span></label>
                    <input id="v-order" #vo inputmode="numeric" [value]="order()" (input)="order.set(vo.value)" />
                  </div>
                  <app-change-fields prefix="v" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
                  <div class="actions">
                    <button type="submit" class="primary" [disabled]="busy()">Add the value</button>
                    <button type="button" (click)="close()">Cancel</button>
                  </div>
                </form>
              }
              @case ('edit-value') {
                <form class="edit confirm" (submit)="saveValue($event, l.code)" novalidate [attr.aria-label]="'Change a value of ' + l.label">
                  @if (failure(); as message) {
                    <p class="message error" role="alert">{{ message }}</p>
                  }
                  <p>Code: {{ editedCode() }}</p>
                  <div class="field">
                    <label for="e-label">Label</label>
                    <input id="e-label" #el aria-required="true" [value]="label()" (input)="label.set(el.value)" />
                  </div>
                  <div class="field">
                    <label for="e-order">Order</label>
                    <input id="e-order" #eo inputmode="numeric" [value]="order()" (input)="order.set(eo.value)" />
                  </div>
                  <div class="field check">
                    <input id="e-active" type="checkbox" #ea [checked]="active()" (change)="active.set(ea.checked)" />
                    <label for="e-active">In use (offered in forms)</label>
                  </div>
                  <app-change-fields prefix="e" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
                  <div class="actions">
                    <button type="submit" class="primary" [disabled]="busy()">Save</button>
                    <button type="button" (click)="close()">Cancel</button>
                  </div>
                </form>
              }
              @case ('delete-list') {
                <form class="edit confirm" (submit)="deleteList($event, l.code)" novalidate [attr.aria-label]="'Delete ' + l.label">
                  <p>Delete the list {{ l.label }} and its values?</p>
                  @if (failure(); as message) {
                    <p class="message error" role="alert">{{ message }}</p>
                  }
                  <app-change-fields prefix="d" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
                  <div class="actions">
                    <button type="submit" class="danger" [disabled]="busy()">Delete</button>
                    <button type="button" (click)="close()">Cancel</button>
                  </div>
                </form>
              }
              @default {
                @if (editing().kind === 'none') {
                  <div class="actions">
                    <button type="button" (click)="open({ kind: 'add-value', list: l.code })">Add a value to {{ l.label }}</button>
                    @if (l.attributes.length === 0 && !l.rel_attributes?.length) {
                      <button type="button" class="danger" (click)="open({ kind: 'delete-list', list: l.code })">Delete the list</button>
                    }
                  </div>
                }
              }
            }
          }
        </section>
      }
    } @else {
      <p class="message" role="status">Loading…</p>
    }
  `,
})
export class LookupLists {
  protected readonly rights = inject(Rights);
  private readonly api = inject(ApiService);
  private readonly catalog = inject(CatalogApi);
  private readonly writer = inject(Author);

  protected readonly lists = signal<LookupList[] | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly editing = signal<Editing>({ kind: 'none' });
  protected readonly code = signal('');
  protected readonly label = signal('');
  protected readonly description = signal('');
  protected readonly order = signal('');
  protected readonly active = signal(true);
  protected readonly editedCode = signal('');
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  protected readonly failure = signal<string | null>(null);
  protected readonly done = signal<string | null>(null);
  protected readonly busy = signal(false);

  constructor() {
    void this.load();
  }

  /** The form open under a list, if any. */
  protected formFor(list: string): Editing['kind'] {
    const e = this.editing();
    return 'list' in e && e.list === list ? e.kind : 'none';
  }

  protected open(editing: Editing): void {
    this.code.set('');
    this.label.set('');
    this.description.set('');
    this.order.set('');
    this.active.set(true);
    this.failure.set(null);
    this.done.set(null);
    this.editing.set(editing);
  }

  protected openValue(list: string, value: LookupValue): void {
    this.open({ kind: 'edit-value', list, value });
    this.editedCode.set(value.code);
    this.label.set(value.label);
    this.order.set(String(value.sort_order));
    this.active.set(value.active);
  }

  protected close(): void {
    this.editing.set({ kind: 'none' });
    this.failure.set(null);
  }

  protected async createList(event: Event): Promise<void> {
    event.preventDefault();
    const code = this.code().trim();
    const label = this.label().trim();
    if (!LIST_CODE.test(code) || !label) {
      this.failure.set('Give a code (lower-case letters, digits and _, starting with a letter) and a label.');
      return;
    }
    const description = this.description().trim() || null;
    await this.run(() => this.catalog.createLookupList({ code, label, description }, this.change()), 'The list is added.', 'The list', 'a list with this code exists already.');
  }

  protected async addValue(event: Event, list: string): Promise<void> {
    event.preventDefault();
    const code = this.code().trim();
    const label = this.label().trim();
    const order = this.orderValue();
    if (!VALUE_CODE.test(code) || !label) {
      this.failure.set('Give a code (lower-case letters, digits, _, . and -) and a label.');
      return;
    }
    if (order === false) {
      this.failure.set('The order must be a whole number.');
      return;
    }
    const body = { code, label, ...(order === null ? {} : { sort_order: order }) };
    await this.run(() => this.catalog.createLookupValue(list, body, this.change()), 'The value is added.', 'The value', 'this list has a value with this code already.');
  }

  protected async saveValue(event: Event, list: string): Promise<void> {
    event.preventDefault();
    const label = this.label().trim();
    const order = this.orderValue();
    if (!label) {
      this.failure.set('Give a label.');
      return;
    }
    if (order === false || order === null) {
      this.failure.set('The order must be a whole number.');
      return;
    }
    const body = { label, sort_order: order, active: this.active() };
    await this.run(() => this.catalog.updateLookupValue(list, this.editedCode(), body, this.change()), 'The value is saved.', 'The value', '');
  }

  protected async deleteList(event: Event, list: string): Promise<void> {
    event.preventDefault();
    await this.run(() => this.catalog.deleteLookupList(list, this.change()), 'The list is deleted.', 'The list', '');
  }

  /** The order typed: a whole number, null when empty, false when it is not a number. */
  private orderValue(): number | null | false {
    const text = this.order().trim();
    if (!text) {
      return null;
    }
    return /^-?\d+$/.test(text) && Math.abs(Number(text)) <= 1_000_000 ? Number(text) : false;
  }

  private change(): Change {
    this.writer.remember(this.author());
    return { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
  }

  private async run(write: () => Promise<unknown>, done: string, what: string, taken: string): Promise<void> {
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.failure.set(null);
    try {
      await write();
      this.editing.set({ kind: 'none' });
      this.done.set(done);
      await this.load();
    } catch (e) {
      this.failure.set(catalogSaveError(e, what, taken));
    } finally {
      this.busy.set(false);
    }
  }

  private async load(): Promise<void> {
    try {
      this.lists.set(await this.api.lookupLists());
      this.error.set(null);
    } catch (e) {
      this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The lists'));
    }
  }
}
