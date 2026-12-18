import { DatePipe } from '@angular/common';
import { Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { CiSoftware, SoftwareItem, SoftwareList, UploadedList } from './api';
import { ApiError } from './api.service';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { errorText } from './format';
import { anyLicence, licencesText } from './licences';
import { SoftwareApi } from './software-api';

// The "Software" section of the item page (ADR 0038): the software lists that reach the item, their components, and
// the upload of an SBOM. The item page loads this file on first use (`@defer`), so the first download does not grow.

/** The largest file the server takes. */
export const SBOM_MAX_BYTES = 10 * 1024 * 1024;

const PAGE = 100;

/** The text of an SBOM file read as JSON, or what is wrong with it, in words. */
export function parseSbom(text: string): { doc: Record<string, unknown> } | { problem: string } {
  let doc: unknown;
  try {
    doc = JSON.parse(text);
  } catch {
    return { problem: 'The file is not JSON. Choose a CycloneDX SBOM in JSON.' };
  }
  if (typeof doc !== 'object' || doc === null || Array.isArray(doc) || (doc as Record<string, unknown>)['bomFormat'] !== 'CycloneDX') {
    return { problem: 'The file is not a CycloneDX SBOM in JSON.' };
  }
  return { doc: doc as Record<string, unknown> };
}

/** What a list describes: "shop 1.0", or the artifact it is about. */
export function subjectText(list: SoftwareList): string {
  if (list.subject_name) {
    return list.subject_version ? `${list.subject_name} ${list.subject_version}` : list.subject_name;
  }
  if (list.subject_hash) {
    return `${list.subject_hash_kind === 'image_digest' ? 'Image' : 'File'} ${list.subject_hash}`;
  }
  return list.kind === 'packages' ? 'Installed packages' : 'Not named in the file';
}

/** "6 components, 2 not identified, 3 more are external: not part of this software, so not checked". */
export function componentsText(list: SoftwareList): string {
  const what = list.kind === 'packages' ? 'package' : 'component';
  const total = `${list.item_count} ${what}${list.item_count === 1 ? '' : 's'}`;
  const unidentified = list.unidentified_count > 0 ? `${total}, ${list.unidentified_count} not identified` : total;
  const n = list.external_count ?? 0;
  return n > 0
    ? `${unidentified}, ${n} more ${n === 1 ? 'is' : 'are'} external: not part of this software, so not checked`
    : unidentified;
}

/** The message after an upload. */
export function uploadText(list: UploadedList): string {
  if (!list.changed) {
    return 'This item already has this SBOM: nothing changed.';
  }
  return `The SBOM was loaded: ${componentsText(list)}.`;
}

/** The address of the Software page for the package of a component. */
export function packageLink(item: SoftwareItem): { purl: string } | null {
  return item.purl ? { purl: item.purl } : null;
}

@Component({
  selector: 'app-ci-software',
  imports: [DatePipe, RouterLink, ChangeFields],
  template: `
    <h2>Software</h2>
    @if (loadError(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (data(); as d) {
      @if (d.lists.length === 0) {
        <p class="muted">No software list is known for this item.</p>
      } @else {
        <table id="software-lists">
          <caption class="visually-hidden">Software lists of this item</caption>
          <thead>
            <tr>
              <th scope="col">Source</th>
              <th scope="col">Describes</th>
              <th scope="col">Components</th>
              <th scope="col">Received (UTC)</th>
            </tr>
          </thead>
          <tbody>
            @for (l of d.lists; track l.id) {
              <tr>
                <td>{{ l.source_label }}</td>
                <td>{{ subject(l) }}</td>
                <td>{{ components(l) }}</td>
                <td>{{ l.received_at | date: 'yyyy-MM-dd HH:mm' : 'UTC' }} by {{ l.received_by }}</td>
              </tr>
            }
          </tbody>
        </table>
        <form class="inline" role="search" aria-label="Search the components" (submit)="search($event, sq.value)">
          <label for="sw-q">Component</label>
          <input id="sw-q" #sq [value]="query()" />
          <button type="submit">Search</button>
        </form>
        @if (items().length === 0) {
          <p class="muted">No component matches.</p>
        } @else {
          <table id="software-items">
            <caption class="visually-hidden">Components of this item</caption>
            <thead>
              <tr>
                <th scope="col">Package</th>
                <th scope="col">Version</th>
                <th scope="col">Direct</th>
                @if (withLicences()) {
                  <th scope="col">Licences</th>
                }
              </tr>
            </thead>
            <tbody>
              @for (i of items(); track $index) {
                <tr>
                  <td>
                    @if (link(i); as q) {
                      <a routerLink="/software" [queryParams]="q">{{ i.purl }}</a>
                    } @else {
                      {{ i.name }} <span class="muted">(not identified)</span>
                    }
                  </td>
                  <td>{{ i.version ?? '' }}</td>
                  <td>{{ i.direct === null ? '' : i.direct ? 'Yes' : 'No' }}</td>
                  @if (withLicences()) {
                    <td>{{ licences(i.licences) }}</td>
                  }
                </tr>
              }
            </tbody>
          </table>
          @if (items().length < total()) {
            <p class="actions">
              <button type="button" [disabled]="busy()" (click)="more()">Show more components</button>
              <span class="muted">{{ items().length }} of {{ total() }}</span>
            </p>
          }
        }
      }
    } @else {
      <p class="message" role="status">Loading…</p>
    }

    @if (canWrite()) {
      <form class="edit" aria-label="Upload an SBOM" (submit)="upload($event)" novalidate>
        <h3>Upload an SBOM</h3>
        <div class="field">
          <label for="sw-file">SBOM file (CycloneDX JSON)</label>
          <input id="sw-file" type="file" accept=".json,application/json" #fl (change)="chosen.set(fl.files?.item(0) ?? null)" />
        </div>
        <app-change-fields prefix="sw" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
        <div class="actions">
          <button type="submit" class="primary" [disabled]="busy()">Upload</button>
        </div>
        @if (uploadError(); as message) {
          <p class="message error" role="alert">{{ message }}</p>
        }
        @if (uploaded(); as message) {
          <p class="message" role="status">{{ message }}</p>
        }
      </form>
    }
  `,
})
export class CiSoftwarePanel {
  private readonly api = inject(SoftwareApi);
  private readonly writer = inject(Author);

  readonly ciId = input.required<string>();
  readonly canWrite = input(false);

  protected readonly data = signal<CiSoftware | null>(null);
  protected readonly items = signal<SoftwareItem[]>([]);
  protected readonly total = signal(0);
  protected readonly query = signal('');
  protected readonly loadError = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly chosen = signal<File | null>(null);
  protected readonly uploadError = signal<string | null>(null);
  protected readonly uploaded = signal<string | null>(null);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  protected readonly subject = subjectText;
  protected readonly components = componentsText;
  protected readonly link = packageLink;
  protected readonly licences = licencesText;
  /** The column "Licences" shows only when a component of the page names one. */
  protected readonly withLicences = computed(() => anyLicence(this.items()));

  constructor() {
    effect(() => {
      const id = this.ciId();
      untracked(() => {
        // Another item: nothing of the item before stays on the screen.
        this.data.set(null);
        this.uploaded.set(null);
        this.uploadError.set(null);
        void this.load(id, '');
      });
    });
  }

  private async load(id: string, q: string): Promise<void> {
    try {
      const found = await this.api.ciSoftware(id, q, PAGE, 0);
      this.data.set(found);
      this.items.set(found.items);
      this.total.set(found.total);
      this.query.set(q);
      this.loadError.set(null);
    } catch (e) {
      this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'The software of this item'));
    }
  }

  protected search(event: Event, q: string): void {
    event.preventDefault();
    void this.load(this.ciId(), q.trim());
  }

  protected async more(): Promise<void> {
    this.busy.set(true);
    try {
      const next = await this.api.ciSoftware(this.ciId(), this.query(), PAGE, this.items().length);
      this.items.update((list) => [...list, ...next.items]);
      this.total.set(next.total);
    } catch (e) {
      this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'The software of this item'));
    } finally {
      this.busy.set(false);
    }
  }

  protected async upload(event: Event): Promise<void> {
    event.preventDefault();
    if (this.busy()) return;
    this.uploaded.set(null);
    const file = this.chosen();
    if (file === null) {
      this.uploadError.set('Choose a file first.');
      return;
    }
    if (file.size > SBOM_MAX_BYTES) {
      this.uploadError.set('The file is larger than 10 MiB.');
      return;
    }
    let text: string;
    try {
      text = await file.text();
    } catch {
      this.uploadError.set('The file cannot be read. It may have changed: choose it again.');
      return;
    }
    const read = parseSbom(text);
    if ('problem' in read) {
      this.uploadError.set(read.problem);
      return;
    }
    this.busy.set(true);
    try {
      this.writer.remember(this.author());
      const list = await this.api.uploadSbom(this.ciId(), read.doc, { actor: this.author(), reason: this.reason(), ticket: this.ticket() });
      this.uploadError.set(null);
      this.uploaded.set(uploadText(list));
      await this.load(this.ciId(), '');
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      const detail = e instanceof Error ? e.message : '';
      this.uploadError.set(
        status === null ? 'The SBOM could not be uploaded: the server cannot be reached.' : `The SBOM could not be uploaded: ${detail}`,
      );
    } finally {
      this.busy.set(false);
    }
  }
}
