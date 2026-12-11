import { DatePipe } from '@angular/common';
import { Component, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { SavedQuery, SavedQueryPage } from './api';
import { ApiError, ApiService } from './api.service';
import { Author } from './author';
import { classOptions, eolStatusText, errorText, modelText, words } from './format';
import { ShareFields, Visibility, saveRefusal } from './save-search';
import { SavedExportOptions, SavedQueriesApi, sharedWith } from './saved-queries-api';
import { saveFile } from './search-api';
import { QUERY_PARAM, toAddress } from './search-query';

const PAGE_SIZE = 50;

/** The label of each class code, read once per page. */
function classLabels(api: ApiService, into: (labels: Map<string, string>) => void): void {
  api.classes().then(
    (list) => into(new Map(classOptions(list).map((c) => [c.code, c.label.trim()]))),
    () => undefined,
  );
}

const LABELS: Record<string, string> = {
  name: 'Name',
  class: 'Class',
  lifecycle: 'Lifecycle',
  organization: 'Organization',
  criticality: 'Criticality',
  product_model: 'Product model',
  os_model: 'Operating system',
  end_of_support: 'End of support',
  eol_status: 'End of support status',
  created_at: 'Created',
  updated_at: 'Updated',
  last_seen_at: 'Last seen',
};

/** The header of a column of a result. */
export function columnLabel(column: string): string {
  const known = LABELS[column];
  if (known) {
    return known;
  }
  const parts = column.split(':');
  return words(parts.length > 1 ? parts.slice(1).join(' ') : column);
}

/** A cell of a result, as text. */
export function cellText(column: string, value: unknown): string {
  if (value === null || value === undefined) {
    return '';
  }
  if (column === 'eol_status' && typeof value === 'string') {
    return eolStatusText(value);
  }
  if (Array.isArray(value)) {
    return value.map((v) => cellText('', v)).join(', ');
  }
  if (typeof value === 'boolean') {
    return value ? 'Yes' : 'No';
  }
  if (typeof value === 'object') {
    const o = value as Record<string, unknown>;
    if (typeof o['manufacturer'] === 'string' && typeof o['name'] === 'string' && typeof o['version'] === 'string') {
      return modelText({ manufacturer: o['manufacturer'], name: o['name'], version: o['version'] });
    }
    return typeof o['name'] === 'string' ? o['name'] : JSON.stringify(value);
  }
  return String(value);
}

/** The page "Saved searches": the user's searches and those shared with them, with their stars. */
@Component({
  selector: 'app-saved-searches',
  imports: [RouterLink],
  styles: `
    .needs-fix { color: var(--error); }
  `,
  template: `
    <h1>Saved searches</h1>
    <p class="actions"><a routerLink="/search">New search</a></p>
    @if (error(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (list(); as l) {
      @if (l.items.length === 0) {
        <p>No saved searches yet. Run a search, then use "Save this search".</p>
      } @else {
        <table>
          <caption class="visually-hidden">
            Saved searches
          </caption>
          <thead>
            <tr>
              <th scope="col">Name</th>
              <th scope="col">Class</th>
              <th scope="col">Owner</th>
              <th scope="col">Shared with</th>
              <th scope="col">Star</th>
            </tr>
          </thead>
          <tbody>
            @for (q of l.items; track q.code) {
              <tr>
                <th scope="row">
                  <a [routerLink]="['/saved-searches', q.code]">{{ q.name }}</a>
                  @if (q.needs_fix) {
                    <span class="needs-fix">Needs a fix</span>
                  }
                </th>
                <td>{{ q.class ? (labels().get(q.class) ?? q.class) : 'All classes' }}</td>
                <td>{{ q.mine ? 'You' : q.owner_name }}</td>
                <td>{{ shared(q) }}</td>
                <td>
                  <button type="button" class="link" [attr.aria-pressed]="q.favourite" (click)="star(q)" [attr.aria-label]="(q.favourite ? 'Remove the star of ' : 'Star ') + q.name">
                    {{ q.favourite ? 'Starred' : 'Star' }}
                  </button>
                </td>
              </tr>
            }
          </tbody>
        </table>
        @if (l.total > l.items.length) {
          <p class="muted">Showing {{ l.items.length }} of {{ l.total }}.</p>
        }
      }
      @if (starError(); as e) {
        <p class="message error" role="alert">{{ e }}</p>
      }
    } @else {
      <p class="message" role="status">Loading…</p>
    }
  `,
})
export class SavedSearches {
  private readonly savedApi = inject(SavedQueriesApi);
  private readonly author = inject(Author);
  protected readonly list = signal<{ total: number; items: SavedQuery[] } | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly starError = signal<string | null>(null);
  protected readonly labels = signal<Map<string, string>>(new Map());
  protected readonly shared = sharedWith;

  constructor() {
    classLabels(inject(ApiService), (labels) => this.labels.set(labels));
    this.savedApi.list().then(
      (l) => this.list.set(l),
      (e) => this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The saved searches')),
    );
  }

  protected async star(q: SavedQuery): Promise<void> {
    this.starError.set(null);
    try {
      const on = await this.savedApi.star(q.code, !q.favourite, { actor: this.author.name() });
      this.list.update((l) => l && { ...l, items: l.items.map((x) => (x.code === q.code ? { ...x, favourite: on } : x)) });
    } catch {
      this.starError.set('The star could not be changed.');
    }
  }
}

/** The page of one saved search: its items now, as the user may read them, the export, and its settings. */
@Component({
  selector: 'app-saved-search',
  imports: [DatePipe, RouterLink, ShareFields],
  styles: `
    dl { display: grid; grid-template-columns: max-content 1fr; gap: 0.25rem 1rem; }
    dt { font-weight: 600; }
    dd { margin: 0; }
    .line { display: flex; flex-wrap: wrap; gap: 0.75rem; align-items: flex-end; margin: 0.5rem 0; }
    form.edit { display: flex; flex-direction: column; gap: 0.5rem; max-width: 36rem; }
    form.edit label { display: flex; flex-direction: column; gap: 0.25rem; font-weight: 600; }
    code { overflow-wrap: anywhere; }
  `,
  template: `
    @if (loadError(); as message) {
      <h1>Saved search</h1>
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (saved(); as q) {
      <h1>{{ q.name }}</h1>
      @if (q.description) {
        <p>{{ q.description }}</p>
      }
      <dl>
        <dt>Class</dt>
        <dd>{{ q.class ? (labels().get(q.class) ?? q.class) : 'All classes' }}</dd>
        <dt>Owner</dt>
        <dd>{{ q.mine ? 'You' : q.owner_name }}</dd>
        <dt>Shared with</dt>
        <dd>{{ shared(q) }}</dd>
        <dt>Changed</dt>
        <dd>{{ q.updated_at | date: 'medium' }} by {{ q.updated_by }}</dd>
      </dl>
      <p class="actions">
        <a routerLink="/search" [queryParams]="editParams()">Edit the filter</a>
        <button type="button" class="link" [attr.aria-pressed]="q.favourite" (click)="star(q)">{{ q.favourite ? 'Remove the star' : 'Star this search' }}</button>
        @if (!q.may_change) {
          <button type="button" class="link" (click)="copy(q)">Save a copy</button>
        }
      </p>
      @if (q.needs_fix) {
        <p class="message error" role="alert">
          This search needs a fix: {{ q.problem }}.
          @if (q.may_change) {
            Edit the filter, then use "Save the filter into the saved search".
          } @else {
            Ask its owner to fix it.
          }
        </p>
      }
      @if (actionError(); as e) {
        <p class="message error" role="alert">{{ e }}</p>
      }

      <h2>Export</h2>
      <form class="line" aria-label="Export the items" (submit)="$event.preventDefault(); download(q)">
        <label>
          Format
          <select #fmt (change)="format.set(fmt.value === 'xlsx' ? 'xlsx' : 'csv')">
            <option value="csv" [selected]="format() === 'csv'">CSV</option>
            <option value="xlsx" [selected]="format() === 'xlsx'">Excel</option>
          </select>
        </label>
        <button type="submit" [disabled]="exporting()">{{ exporting() ? 'Preparing the file…' : 'Download' }}</button>
      </form>
      @if (exportMessage(); as m) {
        <p class="message" [class.error]="m.error" [attr.role]="m.error ? 'alert' : 'status'">{{ m.text }}</p>
      }
      <p>Scripts and spreadsheets can fetch the file at this address, with a bearer token:</p>
      <p><code>{{ address(q) }}</code></p>

      @if (q.may_change) {
        <h2>Settings</h2>
        @if (!editing()) {
          <p class="actions">
            <button type="button" (click)="startEdit(q)">Change the name or who sees it</button>
            <button type="button" (click)="confirmDelete.set(true)">Delete this search</button>
          </p>
          @if (confirmDelete()) {
            <p role="alert">
              Delete "{{ q.name }}"? Stars on it go too.
              <button type="button" (click)="remove(q)">Delete</button>
              <button type="button" (click)="confirmDelete.set(false)">Keep it</button>
            </p>
          }
        } @else {
          <form class="edit" aria-label="Change the search" (submit)="$event.preventDefault(); saveEdit(q)">
            <label>
              Name
              <input #nameBox maxlength="200" [value]="name()" (input)="name.set(nameBox.value)" />
            </label>
            <label>
              Description
              <textarea #descBox maxlength="2000" rows="2" [value]="description()" (input)="description.set(descBox.value)"></textarea>
            </label>
            <app-share-fields prefix="q-edit" [(visibility)]="visibility" [(organization)]="organization" />
            <p class="actions">
              <button type="submit">Save</button>
              <button type="button" (click)="editing.set(false)">Cancel</button>
            </p>
          </form>
        }
      }

      <h2>Items</h2>
      @if (runError(); as message) {
        <p class="message error" role="alert">{{ message }}</p>
      } @else if (page(); as p) {
        <p class="count" aria-live="polite">
          @if (p.total === 0) {
            No items match.
          } @else {
            Showing {{ p.offset + 1 }}–{{ p.offset + p.items.length }} of {{ p.total }}
          }
        </p>
        @if (p.items.length > 0) {
          <table>
            <caption class="visually-hidden">
              Items that match
            </caption>
            <thead>
              <tr>
                @for (c of p.columns; track c) {
                  <th scope="col">{{ label(c) }}</th>
                }
              </tr>
            </thead>
            <tbody>
              @for (item of p.items; track item.id) {
                <tr>
                  @for (c of p.columns; track c; let first = $first) {
                    @if (first) {
                      <th scope="row">
                        <a [routerLink]="['/cis', item.id]">{{ cell(c, item.cells[c]) || 'Open the item' }}</a>
                      </th>
                    } @else {
                      <td>{{ cell(c, item.cells[c]) || '—' }}</td>
                    }
                  }
                </tr>
              }
            </tbody>
          </table>
        }
        <nav class="paging" aria-label="Pages">
          @if (p.offset > 0) {
            <a [routerLink]="[]" [queryParams]="{ offset: p.offset - p.limit > 0 ? p.offset - p.limit : null }" rel="prev">Previous</a>
          } @else {
            <span class="disabled">Previous</span>
          }
          @if (p.offset + p.items.length < p.total && p.offset + p.limit <= 10000) {
            <a [routerLink]="[]" [queryParams]="{ offset: p.offset + p.limit }" rel="next">Next</a>
          } @else {
            <span class="disabled">Next</span>
          }
        </nav>
      } @else {
        <p class="message" role="status">Loading…</p>
      }
    } @else {
      <h1>Saved search</h1>
      <p class="message" role="status">Loading…</p>
    }
  `,
})
export class SavedSearch {
  private readonly savedApi = inject(SavedQueriesApi);
  private readonly author = inject(Author);
  private readonly router = inject(Router);

  protected readonly saved = signal<SavedQuery | null>(null);
  protected readonly page = signal<SavedQueryPage | null>(null);
  protected readonly loadError = signal<string | null>(null);
  protected readonly runError = signal<string | null>(null);
  protected readonly actionError = signal<string | null>(null);
  protected readonly labels = signal<Map<string, string>>(new Map());
  protected readonly format = signal<NonNullable<SavedExportOptions['format']>>('csv');
  protected readonly exporting = signal(false);
  protected readonly exportMessage = signal<{ text: string; error: boolean } | null>(null);
  protected readonly editing = signal(false);
  protected readonly confirmDelete = signal(false);
  protected readonly name = signal('');
  protected readonly description = signal('');
  protected readonly visibility = signal<Visibility>('private');
  protected readonly organization = signal<string | null>(null);
  protected readonly shared = sharedWith;
  protected readonly cell = cellText;
  protected readonly label = columnLabel;
  private started = false;
  private code = '';
  private latest = 0;

  protected readonly editParams = computed(() => {
    const q = this.saved();
    // The owner (or an administrator) saves the edited filter back into this search: `saved` names it.
    return q ? { [QUERY_PARAM]: toAddress(q.query), saved: q.may_change ? q.code : null } : {};
  });

  constructor() {
    classLabels(inject(ApiService), (labels) => this.labels.set(labels));
    const route = inject(ActivatedRoute);
    const offsetOf = (value: string | null) => {
      const offset = Number(value ?? 0);
      return Number.isInteger(offset) && offset > 0 ? Math.min(offset, 10_000) : 0;
    };
    // A new search runs at the offset of the address; a new offset runs the same search again.
    route.paramMap.pipe(takeUntilDestroyed()).subscribe((params) => {
      if (this.open(params.get('code') ?? '')) {
        void this.run(offsetOf(route.snapshot.queryParamMap.get('offset')));
      }
    });
    route.queryParamMap.pipe(takeUntilDestroyed()).subscribe((params) => {
      if (this.started) {
        void this.run(offsetOf(params.get('offset')));
      }
      this.started = true;
    });
  }

  /** Read the search of the address; false when it is the one shown already. */
  private open(code: string): boolean {
    if (code === this.code) {
      return false;
    }
    this.code = code;
    this.saved.set(null);
    this.loadError.set(null);
    this.savedApi.get(code).then(
      (q) => {
        if (this.code === code) {
          this.saved.set(q);
        }
      },
      (e) => this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'The saved search')),
    );
    return true;
  }

  private async run(offset: number): Promise<void> {
    const call = ++this.latest;
    this.runError.set(null);
    this.page.set(null);
    try {
      const page = await this.savedApi.run(this.code, PAGE_SIZE, offset);
      if (call === this.latest) {
        this.page.set(page);
      }
    } catch (e) {
      if (call !== this.latest) {
        return;
      }
      if (e instanceof ApiError && (e.status === 422 || e.status === 503) && e.message) {
        this.runError.set(`${e.message[0].toUpperCase()}${e.message.slice(1)}.`);
      } else {
        this.runError.set(errorText(e instanceof ApiError ? e.status : null, 'The items'));
      }
    }
  }

  protected address(q: SavedQuery): string {
    return `${location.origin}/saved-queries/${q.code}/export?format=${this.format()}`;
  }

  protected async star(q: SavedQuery): Promise<void> {
    this.actionError.set(null);
    try {
      const on = await this.savedApi.star(q.code, !q.favourite, { actor: this.author.name() });
      this.saved.set({ ...q, favourite: on });
    } catch {
      this.actionError.set('The star could not be changed.');
    }
  }

  protected async copy(q: SavedQuery): Promise<void> {
    this.actionError.set(null);
    try {
      const copy = await this.savedApi.save(
        { name: `Copy of ${q.name}`.slice(0, 200), description: q.description, query: q.query, visibility: 'private' },
        { actor: this.author.name() },
      );
      await this.router.navigate(['/saved-searches', copy.code]);
    } catch (e) {
      this.actionError.set(saveRefusal(e));
    }
  }

  protected async download(q: SavedQuery): Promise<void> {
    if (this.exporting()) {
      return;
    }
    this.exporting.set(true);
    this.exportMessage.set(null);
    try {
      const file = await this.savedApi.exportFile(q.code, { format: this.format() });
      saveFile(file.blob, file.name);
      this.exportMessage.set({ text: `Downloaded ${file.name}.`, error: false });
    } catch (e) {
      const text =
        e instanceof ApiError && e.status === 429
          ? 'Other exports are running. Try again in a moment.'
          : e instanceof ApiError && e.status === 422 && e.message
            ? `${e.message[0].toUpperCase()}${e.message.slice(1)}.`
            : errorText(e instanceof ApiError ? e.status : null, 'The file');
      this.exportMessage.set({ text, error: true });
    } finally {
      this.exporting.set(false);
    }
  }

  protected startEdit(q: SavedQuery): void {
    this.name.set(q.name);
    this.description.set(q.description ?? '');
    this.visibility.set(q.visibility);
    this.organization.set(q.organization?.id ?? null);
    this.actionError.set(null);
    this.editing.set(true);
  }

  protected async saveEdit(q: SavedQuery): Promise<void> {
    const name = this.name().trim();
    if (!name) {
      this.actionError.set('Give the search a name.');
      return;
    }
    const visibility = this.visibility();
    this.actionError.set(null);
    try {
      const changed = await this.savedApi.update(
        q.code,
        {
          name,
          description: this.description().trim() || null,
          visibility,
          organization_id: visibility === 'organization' ? this.organization() : null,
          row_version: q.row_version,
        },
        { actor: this.author.name() },
      );
      this.saved.set(changed);
      this.editing.set(false);
    } catch (e) {
      this.actionError.set(saveRefusal(e));
    }
  }

  protected async remove(q: SavedQuery): Promise<void> {
    this.actionError.set(null);
    try {
      await this.savedApi.remove(q.code, { actor: this.author.name() });
      await this.router.navigate(['/saved-searches']);
    } catch (e) {
      this.confirmDelete.set(false);
      this.actionError.set(saveRefusal(e));
    }
  }
}
