import { Component, computed, effect, inject, input, output, signal, untracked, viewChild } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Contact, ContactRole } from './api';
import { ApiError, ApiService } from './api.service';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { ContactPicker } from './contact-picker';
import { errorText } from './format';
import { partySaveError } from './party';
import { Dialog } from './ui/dialog';
import { focusWhenDrawn } from './ui/later';
import { OpenForm } from './ui/open-form';

/**
 * The contacts of an item: the people and teams with a role on it (owner, support team...). With `canWrite`, add a
 * contact and remove one. The form to add a contact stays closed until "Add a contact" is clicked (UX plan U12).
 * `changed` fires after a change, so the page can show the new history; `reload` reads the contacts again after a
 * change made elsewhere on the page (a quick edit of the owner).
 */
@Component({
  selector: 'app-ci-contacts',
  imports: [Dialog, RouterLink, ChangeFields, ContactPicker, OpenForm],
  template: `
    <h2>Contacts</h2>
    @if (loadError(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (contacts(); as list) {
      @if (list.length === 0) {
        <p class="muted">No contacts are recorded.</p>
      } @else {
        <table>
          <caption class="visually-hidden">People and teams with a role on this item</caption>
          <thead>
            <tr>
              <th scope="col">Role</th>
              <th scope="col">Person or team</th>
              @if (canWrite()) {
                <th scope="col"><span class="visually-hidden">Actions</span></th>
              }
            </tr>
          </thead>
          <tbody>
            @for (c of list; track c.id) {
              <tr>
                <td>{{ c.role_label }}</td>
                <th scope="row">
                  <a [routerLink]="[c.party.kind === 'team' ? '/teams' : '/people', c.party.id]">{{ c.party.name }}</a>
                  <span class="muted"> · {{ c.party.kind === 'team' ? 'Team' : 'Person' }}{{ c.party.active ? '' : ' (inactive)' }}</span>
                </th>
                @if (canWrite()) {
                  <td>
                    @if (removing() === c.id) {
                      <dialog appDialog [labelledby]="'uncontact-' + c.id" (cancelled)="removing.set(null)">
                        <form class="edit confirm" (submit)="remove($event, c)" novalidate [attr.aria-labelledby]="'uncontact-' + c.id">
                          <h3 [id]="'uncontact-' + c.id" tabindex="-1">Remove {{ c.party.name }} as {{ c.role_label.toLowerCase() }}?</h3>
                          @if (removeError(); as message) {
                            <p class="message error" role="alert">{{ message }}</p>
                          }
                          <app-change-fields prefix="cr" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
                          <div class="actions">
                            <button type="submit" class="danger" [disabled]="busy()">Remove</button>
                            <button type="button" (click)="removing.set(null)">Cancel</button>
                          </div>
                        </form>
                      </dialog>
                    } @else {
                      <button type="button" class="link" [id]="'remove-contact-' + c.id" (click)="askRemove(c.id)" [attr.aria-label]="'Remove ' + c.role_label + ' ' + c.party.name">
                        Remove
                      </button>
                    }
                  </td>
                }
              </tr>
            }
          </tbody>
        </table>
      }
      @if (canWrite()) {
        <app-open-form label="Add a contact" buttonId="contact-add-open">
        <ng-template>
        <form class="edit" (submit)="add($event)" novalidate aria-labelledby="contact-add-title">
          <h3 id="contact-add-title">Add a contact</h3>
          <div class="field">
            <label for="c-role">Role</label>
            <select id="c-role" #rl (change)="role.set(rl.value)">
              <option value="" [selected]="!role()">Choose a role</option>
              @for (r of activeRoles(); track r.code) {
                <option [value]="r.code" [selected]="r.code === role()">{{ r.label }}</option>
              }
            </select>
          </div>
          <app-contact-picker label="Person or team" prefix="c-party" [(value)]="party" />
          <app-change-fields prefix="c" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
          @if (addError(); as message) {
            <p class="message error" role="alert">{{ message }}</p>
          }
          <div class="actions">
            <button type="submit" class="primary" [disabled]="busy()">Add contact</button>
            <button type="button" (click)="cancelAdd()">Cancel</button>
          </div>
        </form>
        </ng-template>
        </app-open-form>
      }
    } @else {
      <p class="message" role="status">Loading…</p>
    }
  `,
})
export class CiContacts {
  readonly ciId = input.required<string>();
  readonly canWrite = input(false);
  /** Goes up after a change of the item made elsewhere on the page: the contacts are read again. */
  readonly reload = input(0);
  readonly changed = output<void>();
  private readonly adder = viewChild(OpenForm);

  private readonly api = inject(ApiService);
  private readonly writer = inject(Author);

  protected readonly contacts = signal<Contact[] | null>(null);
  protected readonly roles = signal<ContactRole[]>([]);
  protected readonly activeRoles = computed(() => this.roles().filter((r) => r.active));
  protected readonly loadError = signal<string | null>(null);
  protected readonly addError = signal<string | null>(null);
  protected readonly removeError = signal<string | null>(null);
  protected readonly removing = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly role = signal('');
  protected readonly party = signal<string | null>(null);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  private latest = 0;

  constructor() {
    this.api.contactRoles().then(
      (roles) => this.roles.set(roles),
      () => undefined,
    );
    effect(() => {
      const id = this.ciId();
      this.reload();
      untracked(() => void this.load(id));
    });
  }

  protected askRemove(id: string): void {
    this.removing.set(id);
    this.removeError.set(null);
    focusWhenDrawn(`uncontact-${id}`);
  }

  private change() {
    this.writer.remember(this.author());
    return { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
  }

  protected async add(event: Event): Promise<void> {
    event.preventDefault();
    const party = this.party();
    if (!this.role()) {
      this.addError.set('Choose a role first.');
      return;
    }
    if (!party) {
      this.addError.set('Choose a person or a team first.');
      return;
    }
    const done = await this.run(this.addError, 'The new contact', 'this person or team has this role already.', () =>
      this.api.addContact(this.ciId(), party, this.role(), this.change()),
    );
    if (done) {
      this.party.set(null);
      this.role.set('');
      this.adder()?.close();
    }
  }

  protected cancelAdd(): void {
    this.addError.set(null);
    this.adder()?.close();
  }

  protected async remove(event: Event, c: Contact): Promise<void> {
    event.preventDefault();
    const done = await this.run(this.removeError, 'The removal', '', () => this.api.removeContact(this.ciId(), c.id, this.change()));
    if (done) {
      this.removing.set(null);
    }
  }

  private async run(error: typeof this.addError, what: string, taken: string, action: () => Promise<unknown>): Promise<boolean> {
    if (this.busy()) {
      return false;
    }
    this.busy.set(true);
    error.set(null);
    try {
      await action();
      this.reason.set('');
      this.ticket.set('');
      await this.load(this.ciId());
      this.changed.emit();
      return true;
    } catch (e) {
      error.set(partySaveError(e, what, taken));
      return false;
    } finally {
      this.busy.set(false);
    }
  }

  private async load(id: string): Promise<void> {
    const ticket = ++this.latest;
    try {
      const contacts = await this.api.contacts(id);
      if (ticket === this.latest) {
        this.contacts.set(contacts);
        this.loadError.set(null);
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.contacts.set(null);
        this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'The contacts'));
      }
    }
  }
}
