import { DatePipe } from '@angular/common';
import { Component, computed, effect, inject, input, signal, untracked, viewChild } from '@angular/core';
import { RouterLink } from '@angular/router';
import { TicketLink, TicketSystemList } from './api';
import { ApiError } from './api.service';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { errorText } from './format';
import { safeHref } from './markdown';
import { partySaveError } from './party';
import { NOT_IN_TICKET_TEXT, refMatches } from './ticket-links';
import { TicketApi } from './ticket-api';
import { Dialog } from './ui/dialog';
import { Field, FieldControl } from './ui/field';
import { focusWhenDrawn } from './ui/later';
import { OpenForm } from './ui/open-form';

/** Why a reference cannot be used with this tool, in words; null when it can, or when only the server can tell. */
export function refProblem(ref: string, tool: { name: string; ref_pattern: string | null } | undefined): string | null {
  const value = ref.trim();
  if (!value) {
    return 'Give the reference of the ticket.';
  }
  if (value.length > 100 || NOT_IN_TICKET_TEXT.test(value)) {
    return 'The reference holds at most 100 characters and no invisible character.';
  }
  if (tool && refMatches(tool.ref_pattern, value) === false) {
    return `The reference does not have the form of the references of ${tool.name}.`;
  }
  return null;
}

/**
 * The block "Tickets" of "Files and links" (roadmap 7.4, ADR 0069): the tickets of an outside tool (Jira, GLPI) that
 * the item is linked to, each a link to the ticket. The address comes from the server. Who may change the item
 * (`canWrite`) adds and removes ticket links; an administrator sets up the tools on the page "Ticket tools". Loaded
 * with the links, on first view of the section, so the first download does not grow.
 */
@Component({
  selector: 'app-ci-tickets',
  imports: [DatePipe, RouterLink, ChangeFields, Dialog, Field, FieldControl, OpenForm],
  template: `
    <h3 id="tickets-title">Tickets</h3>
    @if (loadError(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (tickets(); as list) {
      @if (list.length === 0) {
        <p class="muted" id="tickets-none">No tickets are linked.</p>
      } @else {
        <table id="tickets-table">
          <caption class="visually-hidden">Tickets of this item</caption>
          <thead>
            <tr>
              <th scope="col">Ticket</th>
              <th scope="col">Added by</th>
              <th scope="col">Added</th>
              @if (canWrite()) {
                <th scope="col"><span class="visually-hidden">Actions</span></th>
              }
            </tr>
          </thead>
          <tbody>
            @for (t of list; track t.id) {
              <tr>
                <th scope="row">
                  @if (href(t.url); as h) {
                    <a [href]="h" rel="noreferrer">{{ t.system_name }} {{ t.ref }}</a>
                  } @else {
                    {{ t.system_name }} {{ t.ref }}
                  }
                  @if (t.label) {
                    <span class="muted"> · {{ t.label }}</span>
                  }
                </th>
                <td>{{ t.created_by }}</td>
                <td>{{ t.created_at | date: 'yyyy-MM-dd HH:mm' }}</td>
                @if (canWrite()) {
                  <td>
                    @if (removing() === t.id) {
                      <dialog appDialog [labelledby]="'ticket-remove-' + t.id" (cancelled)="removing.set(null)">
                        <form class="edit confirm" (submit)="remove($event, t)" novalidate [attr.aria-labelledby]="'ticket-remove-' + t.id">
                          <h3 [id]="'ticket-remove-' + t.id" tabindex="-1">Remove the link to {{ t.system_name }} {{ t.ref }}?</h3>
                          <p>The ticket itself does not change.</p>
                          <app-change-fields prefix="tr" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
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
                      <button type="button" class="link" [id]="'remove-ticket-' + t.id" (click)="askRemove(t.id)" [attr.aria-label]="'Remove the link to ' + t.system_name + ' ' + t.ref">Remove</button>
                    }
                  </td>
                }
              </tr>
            }
          </tbody>
        </table>
      }
      @if (canWrite()) {
        @if (tools().length === 0) {
          <p class="muted" id="tickets-no-tool">
            No ticket tool is set up.
            @if (systems()?.may_manage) {
              <a routerLink="/ticket-tools">Set up a ticket tool</a>
            } @else {
              An administrator sets them up.
            }
          </p>
        } @else {
          <app-open-form label="Add a ticket link" buttonId="ticket-add-open">
            <ng-template>
              <form class="edit" (submit)="add($event)" novalidate aria-labelledby="ticket-add-title">
                <h3 id="ticket-add-title">Add a ticket link</h3>
                <div appField label="Tool" for="ticket-system">
                  <select id="ticket-system" appControl #ts (change)="system.set(ts.value)">
                    @for (s of tools(); track s.code) {
                      <option [value]="s.code" [selected]="s.code === chosen()?.code">{{ s.name }}</option>
                    }
                  </select>
                </div>
                <div appField label="Reference" for="ticket-ref" hint="For example: OPS-12">
                  <input id="ticket-ref" appControl #tf maxlength="100" [value]="ref()" (input)="ref.set(tf.value)" />
                </div>
                <div appField label="Label" for="ticket-label" [optional]="true" hint="For example: Disk replaced">
                  <input id="ticket-label" appControl #tl maxlength="200" [value]="label()" (input)="label.set(tl.value)" />
                </div>
                <app-change-fields prefix="ta" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
                @if (addError(); as message) {
                  <p class="message error" role="alert">{{ message }}</p>
                }
                <div class="actions">
                  <button type="submit" class="primary" [disabled]="busy()">Add ticket link</button>
                  <button type="button" (click)="cancelAdd()">Cancel</button>
                </div>
              </form>
            </ng-template>
          </app-open-form>
        }
      }
    } @else {
      <p class="message" role="status">Loading…</p>
    }
  `,
})
export class CiTickets {
  readonly ciId = input.required<string>();
  /** May the person change the item (class right `update`, write access to its organization, a live item)? */
  readonly canWrite = input(false);
  private readonly adder = viewChild(OpenForm);
  private readonly api = inject(TicketApi);
  private readonly writer = inject(Author);

  protected readonly tickets = signal<TicketLink[] | null>(null);
  protected readonly systems = signal<TicketSystemList | null>(null);
  /** The tools that are on: the default one first. */
  protected readonly tools = computed(() => {
    const all = this.systems();
    const on = (all?.items ?? []).filter((s) => s.active);
    return [...on.filter((s) => s.code === all?.default_code), ...on.filter((s) => s.code !== all?.default_code)];
  });
  protected readonly system = signal('');
  protected readonly chosen = computed(() => this.tools().find((s) => s.code === this.system()) ?? this.tools()[0]);
  protected readonly loadError = signal<string | null>(null);
  protected readonly addError = signal<string | null>(null);
  protected readonly removeError = signal<string | null>(null);
  protected readonly removing = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly ref = signal('');
  protected readonly label = signal('');
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  protected readonly href = safeHref;
  private asked = 0;

  constructor() {
    effect(() => {
      const id = this.ciId();
      untracked(() => {
        this.tickets.set(null);
        void this.load(id);
      });
    });
    // Without the tools, the list still shows; only "Add a ticket link" needs them.
    this.api.systems().then(
      (s) => this.systems.set(s),
      () => this.systems.set(null),
    );
  }

  private change() {
    this.writer.remember(this.author());
    return { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
  }

  protected askRemove(id: string): void {
    this.removeError.set(null);
    this.removing.set(id);
    focusWhenDrawn(`ticket-remove-${id}`);
  }

  protected async add(event: Event): Promise<void> {
    event.preventDefault();
    const tool = this.chosen();
    const problem = tool ? refProblem(this.ref(), tool) : 'Choose a tool.';
    if (problem) {
      this.addError.set(problem);
      return;
    }
    const label = this.label().trim();
    if (label && NOT_IN_TICKET_TEXT.test(label)) {
      this.addError.set('The label must be on one line and hold no invisible character.');
      return;
    }
    const done = await this.run(this.addError, 'The ticket link', () =>
      this.api.addTicket(this.ciId(), tool!.code, this.ref().trim(), label || null, this.change()),
    );
    if (done) {
      this.ref.set('');
      this.label.set('');
      this.adder()?.close();
    }
  }

  protected cancelAdd(): void {
    this.addError.set(null);
    this.ref.set('');
    this.label.set('');
    this.adder()?.close();
  }

  protected async remove(event: Event, link: TicketLink): Promise<void> {
    event.preventDefault();
    if (await this.run(this.removeError, 'The removal', () => this.api.removeTicket(link.id, this.change()))) {
      this.removing.set(null);
      focusWhenDrawn('ticket-add-open');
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
      this.reason.set('');
      this.ticket.set('');
      await this.load(this.ciId());
      return true;
    } catch (e) {
      error.set(partySaveError(e, what, 'the item has a link to this ticket already.'));
      return false;
    } finally {
      this.busy.set(false);
    }
  }

  private async load(id: string): Promise<void> {
    const asked = ++this.asked;
    try {
      const found = await this.api.tickets(id);
      if (asked === this.asked) {
        this.tickets.set(found.items);
        this.loadError.set(null);
      }
    } catch (e) {
      if (asked === this.asked) {
        this.tickets.set(null);
        this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'The tickets'));
      }
    }
  }
}
