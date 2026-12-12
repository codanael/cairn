import { DatePipe } from '@angular/common';
import { Component, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { SavedQuery, SavedQueryPage } from './api';
import { ApiError, ApiService } from './api.service';
import { Author } from './author';
import { classOptions, errorText } from './format';
import { cellText, columnLabel } from './result-cells';
import { ShareFields, Visibility, saveRefusal } from './save-search';
import { SavedExportOptions, SavedQueriesApi, sharedWith } from './saved-queries-api';
import { saveFile } from './search-api';
import { QUERY_PARAM, toAddress } from './search-query';
import { Facts } from './ui/facts';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Pagination } from './ui/pagination';
import { Section } from './ui/section';
import { Pill } from './ui/status';
import { Table, TableScroll } from './ui/table';
import { TableToolbar } from './ui/table-toolbar';

// Given here too for the tests of this page; other pages import them from ./result-cells, not from this page.
export { cellText, columnLabel };

const PAGE_SIZE = 50;

/** The label of each class code, read once per page. */
function classLabels(api: ApiService, into: (labels: Map<string, string>) => void): void {
  api.classes().then(
    (list) => into(new Map(classOptions(list).map((c) => [c.code, c.label.trim()]))),
    () => undefined,
  );
}

/** The page "Saved searches": the user's searches and those shared with them, with their stars. */
@Component({
  selector: 'app-saved-searches',
  imports: [Loading, Message, PageHeader, Pill, RouterLink, Table, TableScroll, TableToolbar],
  host: { class: 'c-page--list' },
  template: `
    <header appPageHeader heading="Saved searches">
      <ng-container ngProjectAs="[pageMeta]"><span>Your searches and the searches shared with you. A star puts a search in "My searches" on the list of items.</span></ng-container>
      <ng-container ngProjectAs="[pageActions]"><a class="c-btn c-btn--primary" routerLink="/search">New search</a></ng-container>
    </header>
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (list(); as l) {
      @if (l.items.length === 0) {
        <p class="c-empty__text">No saved searches yet. Run a search, then use "Save this search".</p>
      } @else {
        <div appTableToolbar>
          <p class="c-table-toolbar__count">
            @if (l.total > l.items.length) {
              Showing {{ l.items.length }} of {{ l.total }}.
            } @else {
              {{ l.total === 1 ? '1 search' : l.total + ' searches' }}
            }
          </p>
        </div>
        <div appTableScroll label="Saved searches">
        <table appTable>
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
                  <a class="c-table__primary" [routerLink]="['/saved-searches', q.code]">{{ q.name }}</a>
                  @if (q.needs_fix) {
                    {{ ' ' }}<span appPill>Needs a fix</span>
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
        </div>
      }
      @if (starError(); as e) {
        <p appMessage kind="error" role="alert">{{ e }}</p>
      }
    } @else {
      <p appLoading>Loading…</p>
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
  imports: [DatePipe, Facts, Loading, Message, PageHeader, Pagination, RouterLink, Section, ShareFields, Table, TableScroll, TableToolbar],
  host: { class: 'c-page--list' },
  styles: `
    .line { display: flex; flex-wrap: wrap; gap: var(--space-3); align-items: flex-end; margin: var(--space-2) 0; }
    .line label { display: grid; gap: var(--space-1); font-weight: 600; font-size: 13px; color: var(--text-muted); }
    .line select { font-weight: 400; color: var(--text); }
    form.edit { display: grid; gap: var(--space-4); max-width: var(--content-form); }
    form.edit label { display: grid; gap: var(--space-1); font-weight: 600; color: var(--text-strong); }
    form.edit label > input, form.edit label > textarea { font-weight: 400; width: 100%; max-width: none; box-sizing: border-box; }
    code { overflow-wrap: anywhere; }
    .facts { max-width: var(--content-form); }
  `,
  template: `
    @if (loadError(); as message) {
      <header appPageHeader heading="Saved search"></header>
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (saved(); as q) {
      <p class="c-back"><a routerLink="/saved-searches">← All saved searches</a></p>
      <header appPageHeader [heading]="q.name">
        @if (q.description) {
          <ng-container ngProjectAs="[pageMeta]"><span>{{ q.description }}</span></ng-container>
        }
        <ng-container ngProjectAs="[pageActions]">
          <button type="button" class="link" [attr.aria-pressed]="q.favourite" (click)="star(q)">{{ q.favourite ? 'Remove the star' : 'Star this search' }}</button>
          @if (!q.may_change) {
            <button type="button" (click)="copy(q)">Save a copy</button>
          }
          <a class="c-btn c-btn--primary" routerLink="/search" [queryParams]="editParams()">Edit the filter</a>
        </ng-container>
      </header>
      <dl appFacts>
        <dt>Class</dt>
        <dd>{{ q.class ? (labels().get(q.class) ?? q.class) : 'All classes' }}</dd>
        <dt>Owner</dt>
        <dd>{{ q.mine ? 'You' : q.owner_name }}</dd>
        <dt>Shared with</dt>
        <dd>{{ shared(q) }}</dd>
        <dt>Changed</dt>
        <dd>{{ q.updated_at | date: 'medium' }} by {{ q.updated_by }}</dd>
      </dl>
      @if (q.needs_fix) {
        <p appMessage kind="error" role="alert">
          This search needs a fix: {{ q.problem }}.
          @if (q.may_change) {
            Edit the filter, then use "Save the filter into the saved search".
          } @else {
            Ask its owner to fix it.
          }
        </p>
      }
      @if (actionError(); as e) {
        <p appMessage kind="error" role="alert">{{ e }}</p>
      }

      <section appSection id="export">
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
        <p appMessage [kind]="m.error ? 'error' : 'success'" [attr.role]="m.error ? 'alert' : 'status'">{{ m.text }}</p>
      }
      <p class="hint">Scripts and spreadsheets can fetch the file at this address, with a bearer token:</p>
      <p><code>{{ address(q) }}</code></p>
      </section>

      @if (q.may_change) {
        <section appSection id="settings">
        <h2>Settings</h2>
        @if (!editing()) {
          <p class="actions">
            <button type="button" (click)="startEdit(q)">Change the name or who sees it</button>
            <button type="button" class="danger" (click)="confirmDelete.set(true)">Delete this search</button>
          </p>
          @if (confirmDelete()) {
            <p role="alert" class="confirm">
              Delete "{{ q.name }}"? Stars on it go too.
              <button type="button" class="danger" (click)="remove(q)">Delete</button>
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
        </section>
      }

      <section appSection id="items">
      <h2>Items</h2>
      @if (runError(); as message) {
        <p appMessage kind="error" role="alert">{{ message }}</p>
      } @else if (page(); as p) {
        <div appTableToolbar [density]="p.items.length > 0">
          <p class="c-table-toolbar__count" aria-live="polite">
            @if (p.total === 0) {
              No items match.
            } @else {
              Showing {{ p.offset + 1 }}–{{ p.offset + p.items.length }} of {{ p.total }}
            }
          </p>
        </div>
        @if (p.items.length > 0) {
          <div appTableScroll label="Items that match" [top]="p.offset">
          <table appTable>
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
                        <a class="c-table__primary" [routerLink]="['/cis', item.id]">{{ cell(c, item.cells[c]) || 'Open the item' }}</a>
                      </th>
                    } @else {
                      <td>{{ cell(c, item.cells[c]) || '—' }}</td>
                    }
                  }
                </tr>
              }
            </tbody>
          </table>
          </div>
        }
        @if (p.total > 0) {
          <!-- The engine pages up to an offset of 10,000: no Next past it. -->
          <nav appPagination class="paging" [offset]="p.offset" [limit]="p.limit" [shown]="p.items.length" [total]="pagedTotal(p)"></nav>
        }
      } @else {
        <p appLoading>Loading…</p>
      }
      </section>
    } @else {
      <header appPageHeader heading="Saved search"></header>
      <p appLoading>Loading…</p>
    }
  `,
})
export class SavedSearch {
  /** The total the pages count with: the engine pages up to an offset of 10,000. */
  protected pagedTotal(p: SavedQueryPage): number {
    return Math.min(p.total, 10_000 + p.limit);
  }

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
