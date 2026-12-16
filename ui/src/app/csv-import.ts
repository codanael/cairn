import { Component, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { ImportResult, ImportRow } from './api';
import { ApiError, ApiService } from './api.service';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { Form } from './ui/form';
import { FormActions } from './ui/form-actions';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Steps } from './ui/steps';
import { Table, TableScroll } from './ui/table';
import { focusWhenDrawn } from './ui/later';

type Kind = 'cis' | 'relationships';

const SHOWN = 500;
const ACTIONS: Record<ImportRow['action'], string> = {
  create: 'New',
  update: 'Changed',
  unchanged: 'No change',
  error: 'Error',
};

/** Check a CSV file of items or relationships, then import it. */
@Component({
  selector: 'app-csv-import',
  imports: [RouterLink, ChangeFields, Form, FormActions, Message, PageHeader, Steps, Table, TableScroll],
  host: { class: 'c-page--form' },
  styles: `
    .c-import__columns { margin: 0; color: var(--text-muted); }
  `,
  template: `
    <p class="c-back"><a routerLink="/">← All configuration items</a></p>
    <header appPageHeader heading="Import from a CSV file">
      <ng-container ngProjectAs="[pageMeta]">
        <span>
          Columns named differently, or a file from another tool? <a routerLink="/import/file">Import with a column mapping</a>: you choose the field of
          each column and can import all or nothing.
        </span>
      </ng-container>
    </header>
    <ol appSteps [steps]="steps" [current]="step()"></ol>

    <form appForm (submit)="run($event)" novalidate>
      <fieldset class="choices c-choices">
        <legend class="label">The file holds</legend>
        <label class="c-check"><input type="radio" name="kind" value="cis" [checked]="kind() === 'cis'" (change)="setKind('cis')" /> Configuration items</label>
        <label class="c-check">
          <input type="radio" name="kind" value="relationships" [checked]="kind() === 'relationships'" (change)="setKind('relationships')" />
          Relationships
        </label>
      </fieldset>
      @if (kind() === 'cis') {
        <p class="c-import__columns" id="columns">
          Columns: <code>class</code>, <code>name</code>, <code>lifecycle</code> (optional), <code>criticality</code> (optional:
          critical, high, medium or low), then one column per attribute, for example
          <code>fqdn</code> or <code>cpu_count</code>. A row changes the item of that class with that name, or creates it. An empty cell
          changes nothing.
        </p>
      } @else {
        <p class="c-import__columns" id="columns">
          Columns: <code>source_class</code>, <code>source_name</code>, <code>rel_type</code>, <code>target_class</code>,
          <code>target_name</code>, then one column per attribute of the relationship type, for example <code>port</code>.
          For example: <code>application_instance, billing-prod, runs_on, host, web01</code>. A relationship that exists
          already gets the values of its row; an empty cell changes nothing.
        </p>
      }
      <div class="field c-field">
        <label class="c-field__label" for="i-file">File</label>
        <input id="i-file" type="file" accept=".csv,text/csv" aria-describedby="columns" #file (change)="choose(file.files)" />
      </div>

      @if (failure(); as message) {
        <p appMessage kind="error" role="alert">{{ message }}</p>
      }

      @if (result(); as r) {
        <h2 tabindex="-1" id="i-result">{{ r.applied ? 'Imported' : 'Check' }}</h2>
        <p role="status">{{ summary() }}</p>
        @if (r.rows.length > 0) {
          <div appTableScroll label="Rows of the file">
            <table appTable>
              <caption class="visually-hidden">
                Rows of the file
              </caption>
              <thead>
                <tr>
                  <th scope="col" class="is-num">Line</th>
                  <th scope="col">Item</th>
                  <th scope="col">Result</th>
                </tr>
              </thead>
              <tbody>
                @for (row of shown(); track row.line) {
                  <tr>
                    <td class="is-num">{{ row.line }}</td>
                    <td>
                      @if (row.id && kind() === 'cis' && r.applied) {
                        <a [routerLink]="['/cis', row.id]">{{ row.item }}</a>
                      } @else {
                        {{ row.item }}
                      }
                    </td>
                    <td class="is-wrap">
                      <span [class.field-error]="row.action === 'error'">{{ action(row) }}</span>
                      @for (m of row.messages; track $index) {
                        <div class="field-error">{{ m }}</div>
                      }
                    </td>
                  </tr>
                }
              </tbody>
            </table>
          </div>
          @if (hidden() > 0) {
            <p class="muted">{{ hidden() }} more rows are not shown.</p>
          }
        }
      }

      @if (!result()?.applied) {
        <app-change-fields prefix="i" [section]="true" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
        <div appFormActions [sticky]="true">
          @if (ready()) {
            <button type="submit" class="primary" [disabled]="busy()">Import {{ changes() }} {{ changes() === 1 ? 'row' : 'rows' }}</button>
          } @else {
            <button type="submit" class="primary" [disabled]="busy()">Check the file</button>
          }
        </div>
      }
    </form>
  `,
})
export class CsvImport {
  protected readonly steps = ['Choose the file', 'Check the file', 'Import the rows'];
  private readonly api = inject(ApiService);
  private readonly writer = inject(Author);

  protected readonly kind = signal<Kind>('cis');
  protected readonly file = signal<File | null>(null);
  protected readonly result = signal<ImportResult | null>(null);
  protected readonly failure = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');

  /** A clean check with something to write: the next click imports. */
  protected readonly ready = computed(() => {
    const r = this.result();
    return r !== null && !r.applied && r.errors === 0 && this.changes() > 0;
  });
  /** The step the person is at: the file, its check, its import; all done once imported. */
  protected readonly step = computed(() => (this.result()?.applied ? 3 : this.ready() ? 2 : this.file() ? 1 : 0));
  protected readonly changes = computed(() => {
    const r = this.result();
    return r ? r.created + r.updated : 0;
  });
  /** Errors first, so they are seen in a long file. */
  protected readonly shown = computed(() => {
    const rows = this.result()?.rows ?? [];
    return [...rows.filter((r) => r.action === 'error'), ...rows.filter((r) => r.action !== 'error')].slice(0, SHOWN);
  });
  protected readonly hidden = computed(() => Math.max(0, (this.result()?.rows.length ?? 0) - SHOWN));
  protected readonly summary = computed(() => {
    const r = this.result();
    if (!r) {
      return '';
    }
    const parts = [`${r.created} new`, ...(this.kind() === 'cis' ? [`${r.updated} changed`] : []), `${r.unchanged} without change`];
    if (r.applied) {
      return `${r.total} rows: ${parts.join(', ')}.`;
    }
    if (r.errors > 0) {
      return `${r.total} rows, ${r.errors} with errors. Nothing was imported. Fix the file and check it again.`;
    }
    if (this.changes() === 0) {
      return `${r.total} rows: nothing to change.`;
    }
    return `${r.total} rows: ${parts.join(', ')}. Nothing is imported yet.`;
  });

  protected action(row: ImportRow): string {
    return ACTIONS[row.action];
  }

  protected setKind(kind: Kind): void {
    this.kind.set(kind);
    this.reset();
  }

  protected choose(files: FileList | null): void {
    this.reset();
    this.file.set(files?.item(0) ?? null);
  }

  private reset(): void {
    this.result.set(null);
    this.failure.set(null);
  }

  protected async run(event: Event): Promise<void> {
    event.preventDefault();
    const file = this.file();
    if (this.busy()) {
      return;
    }
    if (file === null) {
      this.failure.set('Choose a file first.');
      return;
    }
    // Read the file at each click, so a file fixed after a check is read again.
    const csv = await readText(file);
    if (typeof csv !== 'string') {
      this.result.set(null);
      this.failure.set(csv.problem);
      return;
    }
    const apply = this.ready();
    this.busy.set(true);
    this.failure.set(null);
    try {
      if (apply) {
        this.writer.remember(this.author());
      }
      const result = await this.api.importCsv(this.kind(), csv, apply, {
        actor: this.author(),
        reason: this.reason(),
        ticket: this.ticket(),
      });
      this.result.set(result);
      focusWhenDrawn('i-result');
    } catch (e) {
      this.failure.set(importErrorText(e));
    } finally {
      this.busy.set(false);
    }
  }
}

function importErrorText(e: unknown): string {
  if (!(e instanceof ApiError) || e.status === null) {
    return 'The file could not be sent: the server cannot be reached.';
  }
  if (e.status === 413) {
    return 'The file is too large. Split it into smaller files.';
  }
  if (e.status === 422 && e.message) {
    return `The file could not be imported: ${e.message}.`;
  }
  return `The file could not be imported: the server answered with an error (${e.status}).`;
}

/** The text of the file, or why it cannot be used. Only UTF-8 is accepted, so no character is changed silently. */
export async function readText(file: Blob): Promise<string | { problem: string }> {
  let bytes: ArrayBuffer;
  try {
    bytes = await file.arrayBuffer();
  } catch {
    return { problem: 'The file cannot be read. It may have changed: choose it again.' };
  }
  try {
    return new TextDecoder('utf-8', { fatal: true }).decode(bytes);
  } catch {
    return { problem: 'The file is not UTF-8 text. Save it as "CSV UTF-8" and choose it again.' };
  }
}
