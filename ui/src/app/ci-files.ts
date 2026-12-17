import { DatePipe } from '@angular/common';
import { Component, effect, inject, input, signal, untracked, viewChild } from '@angular/core';
import { Link } from './api';
import { ApiError } from './api.service';
import { Author } from './author';
import { CiAttachments } from './ci-attachments';
import { CiTickets } from './ci-tickets';
import { ChangeFields } from './change-fields';
import { CollabApi } from './collab-api';
import { errorText } from './format';
import { safeHref } from './markdown';
import { partySaveError } from './party';
import { Dialog } from './ui/dialog';
import { Field, FieldControl } from './ui/field';
import { focusWhenDrawn } from './ui/later';
import { OpenForm } from './ui/open-form';

/** Why an address cannot be a link, in words; null when it can (the rule of the server, ADR 0067). */
export function addressProblem(url: string): string | null {
  const value = url.trim();
  if (!value) {
    return 'Give the address.';
  }
  if (value.length > 2000 || !/^https?:\/\//i.test(value) || !safeHref(value)) {
    return 'The address must start with http:// or https://, name a host without a user name and hold no space or invisible character.';
  }
  return null;
}

/**
 * The characters a link label never holds: the control characters (U+0000-U+001F, U+007F-U+009F) and the invisible
 * format characters (zero-width ones, bidi marks such as U+202E, line and paragraph separators, U+FEFF). Spaces,
 * also the no-break ones, are fine. The same list as `collab.label_ok` of migration 0079.
 */
// eslint-disable-next-line no-control-regex
export const NOT_IN_LABEL = /[\u0000-\u001f\u007f-\u009f\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]/;

/** Why a label cannot be used, in words; null when it can (the rule of the server, ADR 0067). */
export function labelProblem(label: string): string | null {
  if (!label.trim()) {
    return 'Give the label.';
  }
  if (NOT_IN_LABEL.test(label)) {
    return 'The label must be on one line and hold no invisible character.';
  }
  return null;
}

/**
 * The "Files and links" section of the item page (roadmap 7.1, ADR 0067): the files of the item (`ci-attachments.ts`,
 * ADR 0068), then its web links (a runbook, a wiki page, a monitoring board), then its tickets (`ci-tickets.ts`,
 * ADR 0069). Who may change the item (`canWrite`)
 * adds, changes and removes links; the add form stays closed until asked (UX plan U12). The item page loads this file on first
 * view (`@defer`), so the first download does not grow.
 */
@Component({
  selector: 'app-ci-files',
  imports: [DatePipe, CiAttachments, CiTickets, ChangeFields, Dialog, Field, FieldControl, OpenForm],
  template: `
    <h2>Files and links</h2>
    <app-ci-attachments [ciId]="ciId()" [canWrite]="canWrite()" />
    @if (loadError(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (links(); as list) {
      @if (list.length === 0) {
        <p class="muted" id="links-none">No web links are recorded.</p>
      } @else {
        <table id="links-table">
          <caption class="visually-hidden">Web links of this item</caption>
          <thead>
            <tr>
              <th scope="col">Link</th>
              <th scope="col">Added by</th>
              <th scope="col">Last change</th>
              @if (canWrite()) {
                <th scope="col"><span class="visually-hidden">Actions</span></th>
              }
            </tr>
          </thead>
          <tbody>
            @for (l of list; track l.id) {
              <tr>
                <th scope="row">
                  @if (href(l.url); as h) {
                    <a [href]="h" rel="noreferrer">{{ l.label }}</a>
                  } @else {
                    {{ l.label }}
                  }
                  <span class="muted"> · {{ l.url }}</span>
                </th>
                <td>{{ l.created_by }}</td>
                <td>{{ l.updated_at | date: 'yyyy-MM-dd HH:mm' }}</td>
                @if (canWrite()) {
                  <td>
                    @if (changing()?.id === l.id) {
                      <dialog appDialog [labelledby]="'link-change-' + l.id" (cancelled)="changing.set(null)">
                        <form class="edit confirm" (submit)="saveChange($event, l)" novalidate [attr.aria-labelledby]="'link-change-' + l.id">
                          <h3 [id]="'link-change-' + l.id" tabindex="-1">Change the link {{ l.label }}</h3>
                          <div appField label="Label" for="link-change-label">
                            <input id="link-change-label" appControl #cl maxlength="200" [value]="label()" (input)="label.set(cl.value)" />
                          </div>
                          <div appField label="Address" for="link-change-url">
                            <input id="link-change-url" appControl #cu type="url" maxlength="2000" [value]="url()" (input)="url.set(cu.value)" />
                          </div>
                          <app-change-fields prefix="lc" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
                          @if (changeError(); as message) {
                            <p class="message error" role="alert">{{ message }}</p>
                          }
                          <div class="actions">
                            <button type="submit" class="primary" [disabled]="busy()">Save</button>
                            <button type="button" (click)="changing.set(null)">Cancel</button>
                          </div>
                        </form>
                      </dialog>
                    } @else if (removing() === l.id) {
                      <dialog appDialog [labelledby]="'link-remove-' + l.id" (cancelled)="removing.set(null)">
                        <form class="edit confirm" (submit)="remove($event, l)" novalidate [attr.aria-labelledby]="'link-remove-' + l.id">
                          <h3 [id]="'link-remove-' + l.id" tabindex="-1">Remove the link {{ l.label }}?</h3>
                          <app-change-fields prefix="lr" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
                          @if (changeError(); as message) {
                            <p class="message error" role="alert">{{ message }}</p>
                          }
                          <div class="actions">
                            <button type="submit" class="danger" [disabled]="busy()">Remove</button>
                            <button type="button" (click)="removing.set(null)">Cancel</button>
                          </div>
                        </form>
                      </dialog>
                    } @else {
                      <button type="button" class="link" [id]="'change-link-' + l.id" (click)="askChange(l)" [attr.aria-label]="'Change the link ' + l.label">Change</button>
                      <button type="button" class="link" [id]="'remove-link-' + l.id" (click)="askRemove(l.id)" [attr.aria-label]="'Remove the link ' + l.label">Remove</button>
                    }
                  </td>
                }
              </tr>
            }
          </tbody>
        </table>
      }
      @if (canWrite()) {
        <app-open-form label="Add a link" buttonId="link-add-open">
          <ng-template>
            <form class="edit" (submit)="add($event)" novalidate aria-labelledby="link-add-title">
              <h3 id="link-add-title">Add a link</h3>
              <div appField label="Label" for="link-label" hint="For example: Runbook">
                <input id="link-label" appControl #al maxlength="200" [value]="label()" (input)="label.set(al.value)" />
              </div>
              <div appField label="Address" for="link-url" hint="Starts with https:// or http://">
                <input id="link-url" appControl #au type="url" maxlength="2000" [value]="url()" (input)="url.set(au.value)" />
              </div>
              <app-change-fields prefix="la" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
              @if (addError(); as message) {
                <p class="message error" role="alert">{{ message }}</p>
              }
              <div class="actions">
                <button type="submit" class="primary" [disabled]="busy()">Add link</button>
                <button type="button" (click)="cancelAdd()">Cancel</button>
              </div>
            </form>
          </ng-template>
        </app-open-form>
      }
    } @else {
      <p class="message" role="status">Loading…</p>
    }
    <app-ci-tickets [ciId]="ciId()" [canWrite]="canWrite()" />
  `,
})
export class CiFiles {
  readonly ciId = input.required<string>();
  /** May the person change the item (class right `update`, write access to its organization, a live item)? */
  readonly canWrite = input(false);
  private readonly adder = viewChild(OpenForm);
  private readonly collab = inject(CollabApi);
  private readonly writer = inject(Author);

  protected readonly links = signal<Link[] | null>(null);
  protected readonly loadError = signal<string | null>(null);
  protected readonly addError = signal<string | null>(null);
  protected readonly changeError = signal<string | null>(null);
  protected readonly changing = signal<Link | null>(null);
  protected readonly removing = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly label = signal('');
  protected readonly url = signal('');
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  protected readonly href = safeHref;
  private asked = 0;

  constructor() {
    effect(() => {
      const id = this.ciId();
      untracked(() => {
        this.links.set(null);
        void this.load(id);
      });
    });
  }

  private change() {
    this.writer.remember(this.author());
    return { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
  }

  /** The words of the problem with the fields, or null. */
  private problem(): string | null {
    return labelProblem(this.label()) ?? addressProblem(this.url());
  }

  protected askChange(link: Link): void {
    this.label.set(link.label);
    this.url.set(link.url);
    this.changeError.set(null);
    this.changing.set(link);
    focusWhenDrawn(`link-change-${link.id}`);
  }

  protected askRemove(id: string): void {
    this.changeError.set(null);
    this.removing.set(id);
    focusWhenDrawn(`link-remove-${id}`);
  }

  protected async add(event: Event): Promise<void> {
    event.preventDefault();
    const problem = this.problem();
    if (problem) {
      this.addError.set(problem);
      return;
    }
    if (await this.run(this.addError, 'The link', () => this.collab.addLink(this.ciId(), this.label().trim(), this.url().trim(), this.change()))) {
      this.label.set('');
      this.url.set('');
      this.adder()?.close();
    }
  }

  protected cancelAdd(): void {
    this.addError.set(null);
    this.label.set('');
    this.url.set('');
    this.adder()?.close();
  }

  protected async saveChange(event: Event, link: Link): Promise<void> {
    event.preventDefault();
    const problem = this.problem();
    if (problem) {
      this.changeError.set(problem);
      return;
    }
    const body = { label: this.label().trim(), url: this.url().trim(), row_version: link.row_version };
    if (await this.run(this.changeError, 'The link', () => this.collab.updateLink(link.id, body, this.change()))) {
      this.changing.set(null);
      this.label.set('');
      this.url.set('');
      focusWhenDrawn(`change-link-${link.id}`);
    }
  }

  protected async remove(event: Event, link: Link): Promise<void> {
    event.preventDefault();
    if (await this.run(this.changeError, 'The removal', () => this.collab.removeLink(link.id, this.change()))) {
      this.removing.set(null);
      focusWhenDrawn('link-add-open');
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
      error.set(partySaveError(e, what, ''));
      return false;
    } finally {
      this.busy.set(false);
    }
  }

  private async load(id: string): Promise<void> {
    const asked = ++this.asked;
    try {
      const found = await this.collab.links(id);
      if (asked === this.asked) {
        this.links.set(found.items);
        this.loadError.set(null);
      }
    } catch (e) {
      if (asked === this.asked) {
        this.links.set(null);
        this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'The links'));
      }
    }
  }
}
