import { DatePipe } from '@angular/common';
import { Component, effect, inject, input, signal, untracked, viewChild } from '@angular/core';
import { Attachment, AttachmentList } from './api';
import { ApiError } from './api.service';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { CollabApi } from './collab-api';
import { errorText } from './format';
import { partySaveError } from './party';
import { saveFile } from './search-api';
import { Dialog } from './ui/dialog';
import { focusWhenDrawn } from './ui/later';
import { OpenForm } from './ui/open-form';

/** A size in words: `512 bytes`, `12.5 kB`, `10 MB` (1 kB is 1,024 bytes, as the limit of the server). */
export function fileSize(bytes: number): string {
  if (bytes < 1024) {
    return `${bytes} ${bytes === 1 ? 'byte' : 'bytes'}`;
  }
  const [value, unit] = bytes < 1024 * 1024 ? [bytes / 1024, 'kB'] : [bytes / (1024 * 1024), 'MB'];
  return `${Number.isInteger(value) ? value : value.toFixed(1)} ${unit}`;
}

/**
 * The characters a file name never holds: a path (`/`, `\`), the control characters (U+0000-U+001F,
 * U+007F-U+009F) and the invisible format characters (zero-width ones, bidi marks such as U+202E, U+FEFF). The same
 * list as `collab.file_name_ok` of migration 0080.
 */
// eslint-disable-next-line no-control-regex
export const NOT_IN_FILE_NAME = /[/\\\u0000-\u001f\u007f-\u009f\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]/;

/** Why this file cannot be added, in words; null when it can (the rules of the server, ADR 0068). */
export function fileProblem(file: { name: string; size: number }, maxBytes: number): string | null {
  const name = file.name.trim();
  if (!name || name === '.' || name === '..' || name.length > 255 || NOT_IN_FILE_NAME.test(name)) {
    return 'The file name must have 1 to 255 characters and no invisible character. Rename the file and choose it again.';
  }
  if (file.size === 0) {
    return `${name} is empty. Choose another file.`;
  }
  if (file.size > maxBytes) {
    return `${name} is larger than ${fileSize(maxBytes)}. Choose a smaller file.`;
  }
  return null;
}

/** The words of a refused upload: the server says why for a type, a virus, a limit; plain words for the others. */
export function uploadError(e: unknown, name: string, maxBytes: number): string {
  if (e instanceof ApiError && e.status === 413) {
    return `${name} is larger than ${fileSize(maxBytes)}. Choose a smaller file.`;
  }
  if (e instanceof ApiError && e.status === 503) {
    return `${name} could not be checked for viruses, so it was not added. Try again later.`;
  }
  return partySaveError(e, name, '');
}

/**
 * The files of an item, in "Files and links" (roadmap 7.1, ADR 0068): name, size, who added it and when, and
 * "Not scanned" when no virus scan is set up. Every reader may download a file (through the bearer token, then saved
 * as a file; it never opens in the page). Who may change the item (`canWrite`) adds files (a drop zone, or the
 * file field) and removes them. Loaded with the links, on first view of the section, so the first download does not
 * grow.
 */
@Component({
  selector: 'app-ci-attachments',
  imports: [DatePipe, ChangeFields, Dialog, OpenForm],
  styles: `
    :host .c-dropzone {
      display: grid; justify-items: center; gap: var(--space-2); padding: var(--space-6); text-align: center;
      border: var(--stroke-1) dashed var(--border-control); border-radius: var(--radius-md);
      background: var(--bg-sunken); color: var(--text-muted);
    }
    :host .c-dropzone.is-dragover { border-style: solid; border-color: var(--accent); background: var(--accent-soft); }
    :host .c-dropzone[aria-invalid='true'] { border-color: var(--error-fill); }
    :host .c-dropzone p { margin: 0; }
    :host .c-dropzone__title, :host .c-file__name { color: var(--text); overflow-wrap: anywhere; }
  `,
  template: `
    @if (loadError(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (list(); as l) {
      @if (l.items.length === 0) {
        <p class="muted" id="files-none">No files are attached.</p>
      } @else {
        <table id="files-table">
          <caption class="visually-hidden">Files of this item</caption>
          <thead>
            <tr>
              <th scope="col">File</th>
              <th scope="col">Size</th>
              <th scope="col">Added by</th>
              <th scope="col">Added</th>
              <th scope="col"><span class="visually-hidden">Actions</span></th>
            </tr>
          </thead>
          <tbody>
            @for (f of l.items; track f.id) {
              <tr>
                <th scope="row">
                  {{ f.file_name }}
                  @if (f.scan_state === 'not_scanned') {
                    <span class="muted"> · Not scanned</span>
                  }
                </th>
                <td>{{ size(f.size_bytes) }}</td>
                <td>{{ f.created_by }}</td>
                <td>{{ f.created_at | date: 'yyyy-MM-dd HH:mm' }}</td>
                <td>
                  @if (removing() === f.id) {
                    <dialog appDialog [labelledby]="'file-remove-' + f.id" (cancelled)="removing.set(null)">
                      <form class="edit confirm" (submit)="remove($event, f)" novalidate [attr.aria-labelledby]="'file-remove-' + f.id">
                        <h3 [id]="'file-remove-' + f.id" tabindex="-1">Remove the file {{ f.file_name }}?</h3>
                        <p>It is no longer listed nor downloaded. Who added it and who removed it stay in the history.</p>
                        <app-change-fields prefix="fr" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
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
                    <button type="button" class="link" [id]="'download-file-' + f.id" (click)="download(f)" [attr.aria-label]="'Download ' + f.file_name">Download</button>
                    @if (canWrite()) {
                      <button type="button" class="link" [id]="'remove-file-' + f.id" (click)="askRemove(f.id)" [attr.aria-label]="'Remove the file ' + f.file_name">Remove</button>
                    }
                  }
                </td>
              </tr>
            }
          </tbody>
        </table>
      }
      @if (downloadError(); as message) {
        <p class="message error" role="alert">{{ message }}</p>
      }
      @if (canWrite()) {
        @if (l.items.length >= l.max_files) {
          <p class="muted" id="files-full">This item holds {{ l.max_files }} files, the most it may hold. Remove one to add another.</p>
        } @else {
          <app-open-form label="Add a file" buttonId="file-add-open">
            <ng-template>
              <form class="edit" (submit)="add($event)" novalidate aria-labelledby="file-add-title">
                <h3 id="file-add-title">Add a file</h3>
                <div class="c-dropzone" [class.is-dragover]="dragging()" [attr.aria-invalid]="addError() ? 'true' : null"
                  (dragenter)="dragOver($event)" (dragover)="dragOver($event)" (dragleave)="dragLeave($event)" (drop)="drop($event)">
                  @if (chosen(); as file) {
                    <p class="c-file__name" id="file-chosen">{{ file.name }}</p>
                    <p>{{ size(file.size) }}</p>
                  } @else {
                    <p class="c-dropzone__title">Drop a file here, or choose it</p>
                  }
                  <label for="file-input">File</label>
                  <input id="file-input" type="file" #fi (change)="choose(fi.files)" aria-describedby="file-hint" />
                  <p class="c-field__hint" id="file-hint">Up to {{ size(l.max_bytes) }}. Programs and scripts are refused.</p>
                </div>
                <app-change-fields prefix="fa" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
                @if (addError(); as message) {
                  <p class="message error" role="alert">{{ message }}</p>
                }
                <div class="actions">
                  <button type="submit" class="primary" [disabled]="busy()">Add file</button>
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
export class CiAttachments {
  readonly ciId = input.required<string>();
  /** May the person change the item (class right `update`, write access to its organization, a live item)? */
  readonly canWrite = input(false);
  private readonly adder = viewChild(OpenForm);
  private readonly collab = inject(CollabApi);
  private readonly writer = inject(Author);

  protected readonly list = signal<AttachmentList | null>(null);
  protected readonly loadError = signal<string | null>(null);
  protected readonly addError = signal<string | null>(null);
  protected readonly removeError = signal<string | null>(null);
  protected readonly downloadError = signal<string | null>(null);
  protected readonly chosen = signal<File | null>(null);
  protected readonly dragging = signal(false);
  protected readonly removing = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  protected readonly size = fileSize;
  private asked = 0;

  constructor() {
    effect(() => {
      const id = this.ciId();
      untracked(() => {
        this.list.set(null);
        void this.load(id);
      });
    });
  }

  private change() {
    this.writer.remember(this.author());
    return { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
  }

  private maxBytes(): number {
    return this.list()?.max_bytes ?? 10 * 1024 * 1024;
  }

  protected choose(files: FileList | null): void {
    const file = files?.[0] ?? null;
    this.chosen.set(file);
    this.addError.set(file ? fileProblem(file, this.maxBytes()) : null);
  }

  protected dragOver(event: DragEvent): void {
    event.preventDefault();
    this.dragging.set(true);
  }

  /** Leaving the zone ends the highlight; moving over one of its own children (the text, the button) does not. */
  protected dragLeave(event: DragEvent): void {
    const zone = event.currentTarget;
    const to = event.relatedTarget;
    if (zone instanceof Node && to instanceof Node && zone.contains(to)) {
      return;
    }
    this.dragging.set(false);
  }

  protected drop(event: DragEvent): void {
    event.preventDefault();
    this.dragging.set(false);
    this.choose(event.dataTransfer?.files ?? null);
  }

  protected async add(event: Event): Promise<void> {
    event.preventDefault();
    const file = this.chosen();
    if (!file) {
      this.addError.set('Choose a file first.');
      focusWhenDrawn('file-input');
      return;
    }
    const problem = fileProblem(file, this.maxBytes());
    if (problem) {
      this.addError.set(problem);
      return;
    }
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.addError.set(null);
    try {
      await this.collab.addFile(this.ciId(), file, file.name.trim(), this.change());
      this.reason.set('');
      this.ticket.set('');
      this.chosen.set(null);
      await this.load(this.ciId());
      this.adder()?.close();
    } catch (e) {
      this.addError.set(uploadError(e, file.name, this.maxBytes()));
    } finally {
      this.busy.set(false);
    }
  }

  protected cancelAdd(): void {
    this.addError.set(null);
    this.chosen.set(null);
    this.adder()?.close();
  }

  protected async download(file: Attachment): Promise<void> {
    this.downloadError.set(null);
    try {
      saveFile(await this.collab.fileContent(file.id), file.file_name);
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      this.downloadError.set(
        status === 404
          ? `${file.file_name} is no longer there: it may have been removed.`
          : `${file.file_name} could not be downloaded: ${status === null ? 'the server cannot be reached' : `the server answered with an error (${status})`}.`,
      );
    }
  }

  protected askRemove(id: string): void {
    this.removeError.set(null);
    this.removing.set(id);
    focusWhenDrawn(`file-remove-${id}`);
  }

  protected async remove(event: Event, file: Attachment): Promise<void> {
    event.preventDefault();
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.removeError.set(null);
    try {
      await this.collab.removeFile(file.id, this.change());
      this.reason.set('');
      this.ticket.set('');
      this.removing.set(null);
      await this.load(this.ciId());
      focusWhenDrawn('file-add-open');
    } catch (e) {
      this.removeError.set(partySaveError(e, 'The removal', ''));
    } finally {
      this.busy.set(false);
    }
  }

  private async load(id: string): Promise<void> {
    const asked = ++this.asked;
    try {
      const found = await this.collab.files(id);
      if (asked === this.asked) {
        this.list.set(found);
        this.loadError.set(null);
      }
    } catch (e) {
      if (asked === this.asked) {
        this.list.set(null);
        this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'The files'));
      }
    }
  }
}
