import { Component, inject, input, signal } from '@angular/core';
import { SearchQuery } from './api';
import { ApiError } from './api.service';
import { ExportOptions, SearchApi, refusal, saveFile } from './search-api';
import { Message } from './ui/message';

type ExportFormat = NonNullable<ExportOptions['format']>;
type ExportSeparator = NonNullable<ExportOptions['separator']>;
type ExportHeaders = NonNullable<ExportOptions['headers']>;

/**
 * "Export" of a result of the filter engine (roadmap 6.4): a button that opens a small form (format, separator,
 * column names) and downloads the items of `query` as a file. The search page and the item list (UX plan step U10)
 * use it. The form goes across the line of tools it is in.
 *
 * `<app-search-export prefix="s" [query]="applied()" />`
 */
@Component({
  selector: 'app-search-export',
  imports: [Message],
  host: { class: 'export' },
  styles: `
    :host { display: contents; }
    form { flex: 1 0 100%; order: 1; min-width: 0; box-sizing: border-box; margin: 0; padding: var(--space-3) var(--space-4); border: var(--stroke-1) solid var(--border); border-radius: var(--radius-md); }
    fieldset { border: none; padding: 0; margin: 0 0 var(--space-3); min-width: 0; }
    legend { padding: 0; margin-bottom: var(--space-1); font-weight: 600; font-size: 13px; color: var(--text-muted); }
    .line { display: flex; flex-wrap: wrap; gap: var(--space-3); align-items: flex-end; }
    .choices { display: flex; flex-wrap: wrap; gap: var(--space-1) var(--space-4); margin: 0; }
    label.check { display: flex; gap: var(--space-2); align-items: center; font-weight: 400; color: var(--text); }
    label.check input { min-width: 0; }
  `,
  template: `
    <button type="button" (click)="open.set(!open())" [attr.aria-expanded]="open()" [attr.aria-controls]="prefix() + '-export'">Export</button>
    @if (open()) {
      <form [id]="prefix() + '-export'" aria-label="Export the items" (submit)="$event.preventDefault(); download()">
        <p class="muted">The file holds the items of {{ what() }}, up to 100,000, with its columns and order.</p>
        <div class="line">
          <fieldset class="field">
            <legend>Format</legend>
            <div class="choices">
              @for (f of formats; track f.code) {
                <label class="check"><input type="radio" [name]="prefix() + '-format'" [value]="f.code" [checked]="format() === f.code" (change)="format.set(f.code)" />{{ f.label }}</label>
              }
            </div>
          </fieldset>
          @if (format() === 'csv') {
            <fieldset class="field">
              <legend>Separator</legend>
              <div class="choices">
                @for (x of separators; track x.code) {
                  <label class="check"><input type="radio" [name]="prefix() + '-separator'" [value]="x.code" [checked]="separator() === x.code" (change)="separator.set(x.code)" />{{ x.label }}</label>
                }
              </div>
            </fieldset>
          }
          <fieldset class="field">
            <legend>Column names</legend>
            <div class="choices">
              @for (h of headerChoices; track h.code) {
                <label class="check"><input type="radio" [name]="prefix() + '-headers'" [value]="h.code" [checked]="headers() === h.code" (change)="headers.set(h.code)" />{{ h.label }}</label>
              }
            </div>
          </fieldset>
          <button type="submit" [disabled]="exporting()">{{ exporting() ? 'Preparing the file…' : 'Download' }}</button>
        </div>
        @if (error(); as e) {
          <p appMessage kind="error" role="alert">{{ e }}</p>
        } @else if (exported(); as name) {
          <p appMessage kind="success" role="status">Downloaded {{ name }}.</p>
        }
      </form>
    }
  `,
})
export class SearchExport {
  /** The start of the ids of the form: `<prefix>-export`, and of the names of its choices. */
  readonly prefix = input.required<string>();
  /** The query whose items the file holds. */
  readonly query = input.required<SearchQuery>();
  /** What the file holds, in the sentence of the form. */
  readonly what = input('the search you ran');

  private readonly api = inject(SearchApi);
  protected readonly open = signal(false);
  protected readonly formats: { code: ExportFormat; label: string }[] = [
    { code: 'csv', label: 'CSV' },
    { code: 'xlsx', label: 'Excel' },
  ];
  protected readonly separators: { code: ExportSeparator; label: string }[] = [
    { code: 'comma', label: 'Comma' },
    { code: 'semicolon', label: 'Semicolon (Excel in French)' },
  ];
  protected readonly headerChoices: { code: ExportHeaders; label: string }[] = [
    { code: 'codes', label: 'Codes, to import the file again' },
    { code: 'labels', label: 'Labels' },
  ];
  protected readonly format = signal<ExportFormat>('csv');
  protected readonly separator = signal<ExportSeparator>('comma');
  protected readonly headers = signal<ExportHeaders>('codes');
  protected readonly exporting = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly exported = signal<string | null>(null);

  /** Download the items of the query, with the options of the form. */
  protected async download(): Promise<void> {
    if (this.exporting()) {
      return;
    }
    this.exporting.set(true);
    this.error.set(null);
    this.exported.set(null);
    const format = this.format();
    try {
      const file = await this.api.exportFile(this.query(), {
        format,
        headers: this.headers(),
        ...(format === 'csv' ? { separator: this.separator() } : {}),
      });
      saveFile(file.blob, file.name);
      this.exported.set(file.name);
    } catch (e) {
      this.error.set(e instanceof ApiError && e.status === 429 ? 'Other exports are running. Try again in a moment.' : refusal(e, 'The file'));
    } finally {
      this.exporting.set(false);
    }
  }
}
