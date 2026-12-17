import { NgTemplateOutlet } from '@angular/common';
import { Component, inject, signal, viewChild } from '@angular/core';
import { TicketSystem, TicketSystemList } from './api';
import { ApiError, Change } from './api.service';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { errorText } from './format';
import { partySaveError } from './party';
import { NOT_IN_TICKET_TEXT, templateProblem, ticketUrl } from './ticket-links';
import { TicketApi } from './ticket-api';
import { Dialog } from './ui/dialog';
import { Field, FieldControl } from './ui/field';
import { focusWhenDrawn } from './ui/later';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { OpenForm } from './ui/open-form';
import { PageHeader } from './ui/page-header';
import { Table, TableScroll } from './ui/table';

/** The reference shown in the example of a tool. */
const SAMPLE_REF = 'OPS-12';

/** Why the fields of a tool cannot be saved, in words; null when they can (the rules of migration 0081). */
export function toolProblem(tool: { code?: string; name: string; url_template: string; ref_pattern: string }): string | null {
  if (tool.code !== undefined && !/^[a-z][a-z0-9-]{0,39}$/.test(tool.code.trim())) {
    return 'The code holds 1 to 40 small letters, digits or -, and starts with a letter.';
  }
  if (!tool.name.trim() || NOT_IN_TICKET_TEXT.test(tool.name)) {
    return 'Give the name, on one line.';
  }
  const problem = templateProblem(tool.url_template);
  if (problem) {
    return problem;
  }
  if (tool.ref_pattern.length > 200 || /\\[1-9]/.test(tool.ref_pattern)) {
    return 'The form of the references holds at most 200 characters and no back reference (\\1 to \\9).';
  }
  return null;
}

/**
 * The page "Ticket tools" (`/ticket-tools`, roadmap 7.4, ADR 0069), in the Administration area: the tools where the
 * tickets live (Jira, GLPI), each with the address of a ticket and the form of its references. An item links to a
 * ticket by its reference; the default tool also links the ticket of each change in the history of an item. Cairn
 * never connects to the tool. Everyone may read the page; administrators add, change and remove tools.
 */
@Component({
  selector: 'app-ticket-tools',
  imports: [NgTemplateOutlet, ChangeFields, Dialog, Field, FieldControl, Loading, Message, OpenForm, PageHeader, Table, TableScroll],
  host: { class: 'c-page--list' },
  template: `
    <header appPageHeader heading="Ticket tools">
      <ng-container ngProjectAs="[pageMeta]">
        <span>
          The tools where your tickets live. An item links to a ticket by its reference, and the address of the ticket
          comes from its tool. The default tool also links the ticket of each change in the history of an item. Cairn
          never connects to these tools.
        </span>
      </ng-container>
    </header>
    @if (done(); as message) {
      <p appMessage kind="success" role="status">{{ message }}</p>
    }
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (list(); as l) {
      @if (l.items.length === 0) {
        <p class="muted" id="tools-none">No ticket tool is set up.</p>
      } @else {
        <div appTableScroll label="Ticket tools">
          <table appTable id="ticket-tools">
            <caption class="visually-hidden">Ticket tools</caption>
            <thead>
              <tr>
                <th scope="col">Tool</th>
                <th scope="col">Code</th>
                <th scope="col">Address of a ticket</th>
                <th scope="col">Form of the references</th>
                <th scope="col">In use</th>
                @if (l.may_manage) {
                  <th scope="col"><span class="visually-hidden">Actions</span></th>
                }
              </tr>
            </thead>
            <tbody>
              @for (s of l.items; track s.code) {
                <tr>
                  <th scope="row" class="c-table__primary">
                    {{ s.name }}
                    @if (s.is_default) {
                      <span class="muted"> · Default</span>
                    }
                  </th>
                  <td>{{ s.code }}</td>
                  <td>
                    {{ s.url_template }}
                    @if (example(s); as url) {
                      <div class="muted">{{ sample }} gives {{ url }}</div>
                    }
                  </td>
                  <td>{{ s.ref_pattern ?? 'Any reference' }}</td>
                  <td>{{ s.active ? 'On' : 'Off: no new links' }}</td>
                  @if (l.may_manage) {
                    <td>
                      @if (!changing() && !removing()) {
                        <button type="button" class="link" [id]="'change-tool-' + s.code" (click)="askChange(s)" [attr.aria-label]="'Change the ticket tool ' + s.name">Change</button>
                        <button type="button" class="link" [id]="'remove-tool-' + s.code" (click)="askRemove(s)" [attr.aria-label]="'Remove the ticket tool ' + s.name">Remove</button>
                      }
                    </td>
                  }
                </tr>
              }
            </tbody>
          </table>
        </div>
      }
      @if (changing(); as s) {
        <dialog appDialog labelledby="tool-change-title" (cancelled)="close()">
          <form class="edit confirm" (submit)="saveChange($event, s)" novalidate aria-labelledby="tool-change-title">
            <h2 id="tool-change-title" tabindex="-1">Change the ticket tool {{ s.name }}</h2>
            <ng-container *ngTemplateOutlet="fields; context: { p: 'tc' }" />
            <label class="c-check"><input type="checkbox" id="tc-active" [checked]="active()" (change)="active.set(!active())" /><span>On: items may link to its tickets</span></label>
            <app-change-fields prefix="tcc" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
            @if (failure(); as message) {
              <p class="message error" role="alert">{{ message }}</p>
            }
            <div class="actions">
              <button type="submit" class="primary" [disabled]="busy()">Save</button>
              <button type="button" (click)="close()">Cancel</button>
            </div>
          </form>
        </dialog>
      }
      @if (removing(); as s) {
        <dialog appDialog labelledby="tool-remove-title" (cancelled)="close()">
          <form class="edit confirm" (submit)="remove($event, s)" novalidate aria-labelledby="tool-remove-title">
            <h2 id="tool-remove-title" tabindex="-1">Remove the ticket tool {{ s.name }}?</h2>
            <p>A tool that items link to cannot be removed: turn it off instead, and the links stay.</p>
            <app-change-fields prefix="tr" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
            @if (failure(); as message) {
              <p class="message error" role="alert">{{ message }}</p>
            }
            <div class="actions">
              <button type="submit" class="danger" [disabled]="busy()">Remove</button>
              <button type="button" (click)="close()">Cancel</button>
            </div>
          </form>
        </dialog>
      }
      @if (l.may_manage && !changing() && !removing()) {
        <app-open-form label="Add a ticket tool" buttonId="tool-add-open">
          <ng-template>
            <form class="edit" (submit)="add($event)" novalidate aria-labelledby="tool-add-title">
              <h2 id="tool-add-title">Add a ticket tool</h2>
              <ng-container *ngTemplateOutlet="fields; context: { p: 'ta' }" />
              <div appField label="Code" for="ta-code" hint="Small letters, digits or -, for example jira. It never changes.">
                <input id="ta-code" appControl #tcode maxlength="40" [value]="code()" (input)="code.set(tcode.value)" />
              </div>
              <app-change-fields prefix="tac" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
              @if (failure(); as message) {
                <p class="message error" role="alert">{{ message }}</p>
              }
              <div class="actions">
                <button type="submit" class="primary" [disabled]="busy()">Add tool</button>
                <button type="button" (click)="cancelAdd()">Cancel</button>
              </div>
            </form>
          </ng-template>
        </app-open-form>
      } @else if (!l.may_manage) {
        <p class="muted" id="tools-admin-only">Only an administrator changes the ticket tools.</p>
      }
    } @else {
      <p appLoading>Loading…</p>
    }

    <ng-template #fields let-p="p">
      <div appField label="Name" [for]="p + '-name'" hint="For example: Jira">
        <input [id]="p + '-name'" appControl #tn maxlength="200" [value]="name()" (input)="name.set(tn.value)" />
      </div>
      <div appField label="Address of a ticket" [for]="p + '-template'" hint="With {ref} where the reference goes, for example https://jira.example/browse/{ref}">
        <input [id]="p + '-template'" appControl #tt type="url" maxlength="2000" [value]="template()" (input)="template.set(tt.value)" />
      </div>
      <div appField label="Form of the references" [for]="p + '-pattern'" [optional]="true" hint="A regular expression that a whole reference matches, for example [A-Z][A-Z0-9]+-[0-9]+. Empty: any reference.">
        <input [id]="p + '-pattern'" appControl #tp maxlength="200" [value]="pattern()" (input)="pattern.set(tp.value)" />
      </div>
      <label class="c-check"><input type="checkbox" [id]="p + '-default'" [checked]="isDefault()" (change)="isDefault.set(!isDefault())" /><span>The default tool: the ticket of a change links to it</span></label>
    </ng-template>
  `,
})
export class TicketTools {
  private readonly api = inject(TicketApi);
  private readonly writer = inject(Author);
  private readonly adder = viewChild(OpenForm);

  protected readonly sample = SAMPLE_REF;
  protected readonly list = signal<TicketSystemList | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly failure = signal<string | null>(null);
  protected readonly done = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly changing = signal<TicketSystem | null>(null);
  protected readonly removing = signal<TicketSystem | null>(null);
  protected readonly code = signal('');
  protected readonly name = signal('');
  protected readonly template = signal('');
  protected readonly pattern = signal('');
  protected readonly isDefault = signal(false);
  protected readonly active = signal(true);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');

  constructor() {
    void this.load();
  }

  protected example(s: TicketSystem): string | null {
    return ticketUrl(s, SAMPLE_REF);
  }

  /** Puts the values of tool `s` (or empty ones) in the fields; `keepDone` keeps the message of the last action. */
  private fill(s: TicketSystem | null, keepDone = false): void {
    this.code.set('');
    this.name.set(s?.name ?? '');
    this.template.set(s?.url_template ?? '');
    this.pattern.set(s?.ref_pattern ?? '');
    this.isDefault.set(s?.is_default ?? false);
    this.active.set(s?.active ?? true);
    this.failure.set(null);
    if (!keepDone) {
      this.done.set(null);
    }
  }

  protected askChange(s: TicketSystem): void {
    this.fill(s);
    this.changing.set(s);
    focusWhenDrawn('tool-change-title');
  }

  protected askRemove(s: TicketSystem): void {
    this.fill(null);
    this.removing.set(s);
    focusWhenDrawn('tool-remove-title');
  }

  protected close(): void {
    const s = this.changing() ?? this.removing();
    this.changing.set(null);
    this.removing.set(null);
    this.failure.set(null);
    if (s) {
      focusWhenDrawn(`change-tool-${s.code}`);
    }
  }

  protected cancelAdd(): void {
    this.fill(null);
    this.adder()?.close();
  }

  protected async add(event: Event): Promise<void> {
    event.preventDefault();
    const fields = { code: this.code(), name: this.name(), url_template: this.template(), ref_pattern: this.pattern().trim() };
    const problem = toolProblem(fields);
    if (problem) {
      this.failure.set(problem);
      return;
    }
    const body = {
      code: fields.code.trim(),
      name: fields.name.trim(),
      url_template: fields.url_template.trim(),
      ref_pattern: fields.ref_pattern || null,
      is_default: this.isDefault(),
    };
    const name = body.name;
    if (await this.run(() => this.api.addSystem(body, this.change()), `${name} is added.`, 'The ticket tool')) {
      this.fill(null, true);
      this.adder()?.close();
    }
  }

  protected async saveChange(event: Event, s: TicketSystem): Promise<void> {
    event.preventDefault();
    const fields = { name: this.name(), url_template: this.template(), ref_pattern: this.pattern().trim() };
    const problem = toolProblem(fields);
    if (problem) {
      this.failure.set(problem);
      return;
    }
    const body = {
      name: fields.name.trim(),
      url_template: fields.url_template.trim(),
      ref_pattern: fields.ref_pattern || null,
      is_default: this.isDefault(),
      active: this.active(),
      row_version: s.row_version,
    };
    if (await this.run(() => this.api.updateSystem(s.code, body, this.change()), `${body.name} is saved.`, 'The ticket tool')) {
      this.close();
    }
  }

  protected async remove(event: Event, s: TicketSystem): Promise<void> {
    event.preventDefault();
    if (await this.run(() => this.api.removeSystem(s.code, this.change()), `${s.name} is removed.`, 'The removal')) {
      this.removing.set(null);
      focusWhenDrawn('tool-add-open');
    }
  }

  private change(): Change {
    this.writer.remember(this.author());
    return { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
  }

  private async run(write: () => Promise<unknown>, done: string, what: string): Promise<boolean> {
    if (this.busy()) {
      return false;
    }
    this.busy.set(true);
    this.failure.set(null);
    try {
      await write();
      this.reason.set('');
      this.ticket.set('');
      await this.load();
      this.done.set(done);
      return true;
    } catch (e) {
      this.failure.set(partySaveError(e, what, 'a ticket tool with this code exists already.'));
      return false;
    } finally {
      this.busy.set(false);
    }
  }

  private async load(): Promise<void> {
    try {
      this.list.set(await this.api.systems(true));
      this.error.set(null);
    } catch (e) {
      this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The ticket tools'));
    }
  }
}
