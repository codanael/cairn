import { DatePipe } from '@angular/common';
import { Component, DestroyRef, computed, effect, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { FilterField, SearchPage, SearchQuery } from './api';
import { ApiError } from './api.service';
import { atDate, atOfInput, localInput } from './at-time';
import { ConditionBuilder } from './condition-builder';
import { FilterData, clearUnknown } from './filter-data';
import { eolStatusText, errorText, modelText, words } from './format';
import { SaveSearch } from './save-search';
import { ExportOptions, SearchApi, saveFile } from './search-api';
import { BULK_MAX, BULK_STATE } from './bulk-api';
import { Rights } from './rights';
import { Banner } from './ui/banner';
import { FieldError } from './ui/field';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Pagination } from './ui/pagination';
import { Icon, IconNode } from './ui/icon';
import { arrowDown } from './ui/icons/arrow-down';
import { arrowUp } from './ui/icons/arrow-up';
import { arrowUpDown } from './ui/icons/arrow-up-down';
import { SortDirection, Table, TableScroll } from './ui/table';
import { TableToolbar } from './ui/table-toolbar';
import {
  DEFAULT_COLUMNS,
  DEFAULT_SORT,
  GroupNode,
  MAX_ADDRESS_LENGTH,
  Places,
  QUERY_PARAM,
  SearchState,
  emptyState,
  fromAddress,
  fromQuery,
  linkOptions,
  missing,
  nextSort,
  placeError,
  sentence,
  toAddress,
  toQuery,
} from './search-query';

const PAGE_SIZE = 50;
/** The engine pages up to an offset of 10,000. */
const MAX_OFFSET = 10_000;

@Component({
  selector: 'app-search',
  imports: [DatePipe, RouterLink, Banner, ConditionBuilder, FieldError, Icon, Loading, Message, PageHeader, Pagination, SaveSearch, Table, TableScroll, TableToolbar],
  providers: [FilterData],
  host: { class: 'c-page--list' },
  styles: `
    fieldset { border: none; padding: 0; margin: 0 0 var(--space-3); min-width: 0; }
    legend { font-weight: 600; padding: 0; margin-bottom: var(--space-1); }
    .line { display: flex; flex-wrap: wrap; gap: var(--space-3); align-items: flex-end; }
    .line .field { display: flex; flex-direction: column; gap: var(--space-1); }
    .line .field label, .line .field legend { font-weight: 600; font-size: 13px; color: var(--text-muted); }
    .line input, .line select, .line textarea { min-width: 10rem; }
    .line .choices { flex-direction: row; flex-wrap: wrap; gap: var(--space-1) var(--space-4); margin: 0; }
    .line label.check { display: flex; gap: var(--space-2); align-items: center; font-weight: 400; color: var(--text); }
    .line label.check input { min-width: 0; }
    .sentence { margin: var(--space-3) 0; padding: var(--space-2) var(--space-3); border-left: var(--stroke-2) solid var(--border-control); background: var(--bg-sunken); }
    .s-tools { display: flex; flex-wrap: wrap; align-items: flex-start; gap: var(--space-2) var(--space-3); margin: var(--space-2) 0 var(--space-4); }
    .s-tools > .columns, .s-tools > .export, .s-tools > app-save-search { display: contents; }
    #s-columns, #s-export, .columns > .field-error { flex: 1 0 100%; order: 1; min-width: 0; }
    #s-columns, #s-export { box-sizing: border-box; margin: 0; padding: var(--space-3) var(--space-4); border: var(--stroke-1) solid var(--border); border-radius: var(--radius-md); }
    .columns ol { margin: var(--space-1) 0 var(--space-2); padding-left: var(--space-6); }
    .columns li { display: flex; gap: var(--space-2); align-items: center; margin: var(--space-1) 0; }
    .bulk { display: flex; flex-wrap: wrap; gap: var(--space-2) var(--space-3); align-items: center; margin: var(--space-2) 0; }
    .bulk label.check { display: inline-flex; gap: var(--space-2); align-items: center; }
    .bulk label.check input, input.tick { min-width: 0; }
    input.tick { margin: 0 var(--space-2) 0 0; vertical-align: -2px; }
    .s-sort { display: inline-flex; align-items: center; gap: var(--space-1); margin: 0 -4px; padding: 2px 4px; border: 0; border-radius: var(--radius-sm); background: none; color: inherit; font: inherit; cursor: pointer; }
    .s-sort:hover { background: none; color: var(--text-strong); }
    .s-sort app-icon { display: flex; opacity: 0; }
    .s-sort:hover app-icon, .s-sort:focus-visible app-icon, [aria-sort] > .s-sort app-icon { opacity: 1; }
    [aria-sort] > .s-sort { color: var(--text-strong); }
  `,
  template: `
    <header appPageHeader heading="Search"></header>
    @if (applied().at; as at) {
      <!-- The state of the whole page: the results are the items as they were then (docs/design-system/components/Banner). -->
      <div appBanner kind="past" id="s-as-of">
        <strong>The CMDB as it was on {{ asOf(at) | date: 'd MMMM y' }} at {{ asOf(at) | date: 'HH:mm:ss' }} ({{ asOf(at) | date: 'ZZZZ' }}).</strong>
        <button bannerAction type="button" (click)="backToToday()">Back to today</button>
      </div>
    }
    <form role="search" aria-label="Search configuration items" (submit)="$event.preventDefault(); submit()">
      <div class="filters">
        <div class="field">
          <label for="s-class">Class</label>
          <select id="s-class" #cls (change)="onClass(cls.value)" [attr.aria-invalid]="topError('class') ? true : null" aria-describedby="s-class-err">
            <option value="" [selected]="!form().cls">All classes</option>
            @for (c of classChoices(); track c.code) {
              <option [value]="c.code" [selected]="c.code === form().cls" [style.padding-left.em]="c.depth * 1.5">{{ c.label }}</option>
            }
          </select>
          @if (topError('class'); as e) {
            <p appFieldError id="s-class-err">{{ e }}</p>
          }
        </div>
        <div class="field">
          <label for="s-text">Find in names, attributes and identifiers</label>
          <input id="s-text" type="search" maxlength="200" #find [value]="form().text" (input)="onText(find.value)" [attr.aria-invalid]="topError('text') ? true : null" aria-describedby="s-text-err" />
          @if (topError('text'); as e) {
            <p appFieldError id="s-text-err">{{ e }}</p>
          }
        </div>
        <label class="check">
          <input type="checkbox" #obsolete [checked]="form().includeObsolete" (change)="onObsolete(obsolete.checked)" />
          Include retired and disposed items
        </label>
      </div>

      <fieldset>
        <legend>Conditions</legend>
        <app-condition-builder [root]="form().root" [cls]="form().cls" [version]="rev()" [errors]="nodeErrors()" (changed)="changed()" (removed)="dropError($event)" />
      </fieldset>

      <div class="filters">
        <div class="field">
          <label for="s-at">As of</label>
          <input id="s-at" type="datetime-local" step="1" #asOfField [value]="atInput()" (change)="onAt(asOfField.value)" [attr.aria-invalid]="topError('at') ? true : null" aria-describedby="s-at-hint s-at-err" />
          <p class="hint" id="s-at-hint">Empty: now. Contacts and “last seen” are not kept by date.</p>
          @if (topError('at'); as e) {
            <p appFieldError id="s-at-err">{{ e }}</p>
          }
        </div>
      </div>

      <p class="sentence" aria-live="polite" id="s-sentence">{{ readBack() }}</p>
      @if (formError(); as e) {
        <p appMessage kind="error" role="alert">{{ e }}</p>
      }
      <p class="actions">
        <button type="submit" class="primary">Search</button>
        <button type="button" (click)="startAgain()">Start again</button>
      </p>
    </form>

    <section aria-labelledby="s-results">
      <h2 id="s-results">Results</h2>
      <!-- The tools of the results on one line; a panel opens under the line, across the page. -->
      <div class="s-tools">
      <div class="columns">
        <button type="button" (click)="showColumns.set(!showColumns())" [attr.aria-expanded]="showColumns()" aria-controls="s-columns">Choose columns</button>
        @if (showColumns()) {
          <div id="s-columns">
            <ol aria-label="Columns">
              @for (c of shownColumns(); track c; let i = $index, last = $last) {
                <li>
                  <span>{{ columnLabel(c) }}</span>
                  <button type="button" class="link" [disabled]="i === 0" (click)="moveColumn(i, -1)" [attr.aria-label]="'Move ' + columnLabel(c) + ' up'">Move up</button>
                  <button type="button" class="link" [disabled]="last" (click)="moveColumn(i, 1)" [attr.aria-label]="'Move ' + columnLabel(c) + ' down'">Move down</button>
                  <button type="button" class="link" [disabled]="shownColumns().length === 1" (click)="removeColumn(i)" [attr.aria-label]="'Remove the column ' + columnLabel(c)">Remove</button>
                </li>
              }
            </ol>
            <div class="line">
              <div class="field">
                <label for="s-add-column">Add a column</label>
                <select id="s-add-column" #more>
                  @for (x of columnChoices(); track x.field) {
                    <option [value]="x.field">{{ x.label }}</option>
                  }
                </select>
              </div>
              <button type="button" (click)="addColumn(more.value)">Add</button>
            </div>
          </div>
        }
        @if (topError('columns') || topError('sort'); as e) {
          <p appFieldError>{{ e }}</p>
        }
      </div>
      <div class="export">
        <button type="button" (click)="showExport.set(!showExport())" [attr.aria-expanded]="showExport()" aria-controls="s-export">Export</button>
        @if (showExport()) {
          <form id="s-export" aria-label="Export the items" (submit)="$event.preventDefault(); download()">
            <p class="muted">The file holds the items of the search you ran, up to 100,000, with its columns and order.</p>
            <div class="line">
              <fieldset class="field">
                <legend>Format</legend>
                <div class="choices">
                  @for (f of formats; track f.code) {
                    <label class="check"><input type="radio" name="s-format" [value]="f.code" [checked]="exportFormat() === f.code" (change)="exportFormat.set(f.code)" />{{ f.label }}</label>
                  }
                </div>
              </fieldset>
              @if (exportFormat() === 'csv') {
                <fieldset class="field">
                  <legend>Separator</legend>
                  <div class="choices">
                    @for (x of separators; track x.code) {
                      <label class="check"><input type="radio" name="s-separator" [value]="x.code" [checked]="exportSeparator() === x.code" (change)="exportSeparator.set(x.code)" />{{ x.label }}</label>
                    }
                  </div>
                </fieldset>
              }
              <fieldset class="field">
                <legend>Column names</legend>
                <div class="choices">
                  @for (h of headerChoices; track h.code) {
                    <label class="check"><input type="radio" name="s-headers" [value]="h.code" [checked]="exportHeaders() === h.code" (change)="exportHeaders.set(h.code)" />{{ h.label }}</label>
                  }
                </div>
              </fieldset>
              <button type="submit" [disabled]="exporting()">{{ exporting() ? 'Preparing the file…' : 'Download' }}</button>
            </div>
            @if (exportError(); as e) {
              <p appMessage kind="error" role="alert">{{ e }}</p>
            } @else if (exported(); as name) {
              <p appMessage kind="success" role="status">Downloaded {{ name }}.</p>
            }
          </form>
        }
      </div>
      <app-save-search [query]="applied()" />
      </div>
      @if (tooLong()) {
        <p appMessage role="status">This search is too long to keep in the address of the page. Save this search to share it.</p>
      }
      @if (error(); as message) {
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
        @if ((mayDelete() || mayChange()) && p.total > 0) {
          <p class="actions bulk">
            @if (p.items.length > 0) {
              <label class="check"><input type="checkbox" id="s-tick-page" [checked]="allTicked(p)" (change)="tickPage(p, $any($event.target).checked)" />Tick every item of this page</label>
            }
            @if (mayChange()) {
              <button type="button" id="s-change-ticked" [disabled]="ticked().size === 0 || ticked().size > bulkMax" (click)="bulkTicked('update')">Change the ticked items ({{ ticked().size }})</button>
              <button type="button" id="s-change-all" [disabled]="p.total > bulkMax" (click)="bulkAll('update')">Change all {{ p.total }} results</button>
            }
            @if (mayDelete()) {
              <button type="button" id="s-delete-ticked" [disabled]="ticked().size === 0 || ticked().size > bulkMax" (click)="deleteTicked()">Delete the ticked items ({{ ticked().size }})</button>
              <button type="button" id="s-delete-all" [disabled]="p.total > bulkMax" (click)="deleteAll()">Delete all {{ p.total }} results</button>
            }
            @if (p.total > bulkMax || ticked().size > bulkMax) {
              <span class="muted">At most {{ bulkMax.toLocaleString('en') }} items at a time{{ p.total > bulkMax ? ': add a condition' : '' }}.</span>
            }
          </p>
        }
        @if (p.items.length > 0) {
          <div appTableScroll label="Items that match" [top]="p.offset">
          <table appTable>
            <caption class="visually-hidden">
              Items that match
            </caption>
            <thead>
              <tr>
                @for (c of p.columns; track c) {
                  <th scope="col" [attr.aria-sort]="ariaSort(c)">
                    @if (sortable(c)) {
                      <!-- Not ui/table.ts SortHeader: it would put its code in the first download (docs/ui-design.md). -->
                      <button type="button" class="s-sort" (click)="sortBy(c)">{{ columnLabel(c) }}<app-icon [icon]="sortIcon(c)" size="sm" /></button>
                    } @else {
                      {{ columnLabel(c) }}
                    }
                  </th>
                }
              </tr>
            </thead>
            <tbody>
              @for (item of p.items; track item.id) {
                <tr>
                  @for (c of p.columns; track c; let first = $first) {
                    @if (first) {
                      <th scope="row">
                        @if (mayDelete() || mayChange()) {
                          <input type="checkbox" class="tick" [attr.aria-label]="'Tick ' + (cell(c, item.cells[c]) || 'this item')" [checked]="ticked().has(item.id)" (change)="tick(item.id, $any($event.target).checked)" />
                        }
                        <a class="c-table__primary" [routerLink]="applied().at ? ['/cis', item.id, 'at'] : ['/cis', item.id]" [queryParams]="applied().at ? { at: applied().at } : null">{{ cell(c, item.cells[c]) || 'Open the item' }}</a>
                      </th>
                    } @else {
                      <td [class.eol-ended]="c === 'eol_status' && item.cells[c] === 'ended'">{{ cell(c, item.cells[c]) || '—' }}</td>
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
        @if (p.offset + p.items.length < p.total && p.offset + p.limit > maxOffset) {
          <p class="hint">Add a condition to see the other items.</p>
        }
      } @else {
        <p appLoading>Loading…</p>
      }
    </section>
  `,
})
export class Search {
  private readonly data = inject(FilterData);
  private readonly searchApi = inject(SearchApi);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);
  private readonly rights = inject(Rights);

  protected readonly bulkMax = BULK_MAX;
  /** The items ticked for a bulk change or delete, kept over the pages of one search. */
  protected readonly ticked = signal<ReadonlySet<string>>(new Set());
  /** Tick boxes and the delete actions: for those who may delete items, on the items of today. */
  protected readonly mayDelete = computed(() => this.rights.can('delete') && !this.applied().at);
  /** The change actions: for those who may change items, on the items of today (ADR 0060). */
  protected readonly mayChange = computed(() => this.rights.can('update') && !this.applied().at);

  protected readonly maxOffset = MAX_OFFSET;

  /** The form. Mutated in place by the handlers and the condition builder; `rev` tells that it changed. */
  private state: SearchState = emptyState();
  protected readonly rev = signal(0);

  /** The query of the address, as last searched. */
  protected readonly applied = signal<SearchQuery>({ v: 1 });
  protected readonly page = signal<SearchPage | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly tooLong = signal(false);
  protected readonly formError = signal<string | null>(null);
  protected readonly nodeErrors = signal<Map<number, string>>(new Map());
  private readonly topErrors = signal<Record<string, string>>({});
  protected readonly showColumns = signal(false);
  protected readonly showExport = signal(false);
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
  protected readonly exportFormat = signal<ExportFormat>('csv');
  protected readonly exportSeparator = signal<ExportSeparator>('comma');
  protected readonly exportHeaders = signal<ExportHeaders>('codes');
  protected readonly exporting = signal(false);
  protected readonly exportError = signal<string | null>(null);
  protected readonly exported = signal<string | null>(null);
  private latest = 0;
  /** The last search asked with the button: the check of an older one is not followed when it comes back late. */
  private submitted = 0;
  /** The address this page itself is going to: reaching it keeps the form as it is. Read once, then cleared. */
  private own: string | null = null;
  private focusTimer: ReturnType<typeof setTimeout> | undefined;

  protected readonly classChoices = this.data.classChoices;
  private readonly rootClass = this.data.rootClass;

  protected readonly readBack = computed(() => {
    this.rev();
    const contexts = this.data.contexts(this.state.root, this.state.cls);
    return sentence(this.state, this.data.names(this.state.root, contexts));
  });

  /** The columns of the form: those it names, or the default ones. */
  protected readonly shownColumns = computed(() => {
    this.rev();
    return this.state.columns ?? [...DEFAULT_COLUMNS];
  });

  /** The fields that can be added as a column: those of the class of the query that are not shown yet. */
  protected readonly columnChoices = computed(() => {
    const shown = new Set(this.shownColumns());
    // As of a date, "last seen" is not kept (a heartbeat writes no version).
    const past = this.state.at !== '';
    return this.fields(this.state.cls || this.rootClass()).filter((f) => !shown.has(f.field) && !(past && f.field === 'last_seen_at'));
  });

  constructor() {
    inject(DestroyRef).onDestroy(() => clearTimeout(this.focusTimer));
    // The fields of the class of the search: the columns, and the cells of the results.
    effect(() => {
      this.rev();
      this.data.loadFields(this.state.cls || this.rootClass());
    });
    this.route.queryParamMap.pipe(takeUntilDestroyed()).subscribe((params) => {
      const offset = Number(params.get('offset') ?? 0);
      this.fromAddress(params.get(QUERY_PARAM), Number.isInteger(offset) && offset > 0 ? Math.min(offset, MAX_OFFSET) : 0);
    });
  }

  /** The form, for the template (it reads `rev`, so the template follows the changes). */
  protected form(): SearchState {
    this.rev();
    return this.state;
  }

  protected changed(): void {
    this.rev.update((n) => n + 1);
  }

  /** A condition was removed: its message goes. */
  protected dropError(key: number): void {
    this.nodeErrors.update((all) => {
      const next = new Map(all);
      next.delete(key);
      return next;
    });
  }

  protected fields(classCode: string): FilterField[] {
    return this.data.fields(classCode);
  }

  protected classLabel(code: string): string {
    return this.data.classLabel(code);
  }

  protected topError(name: string): string | null {
    return this.topErrors()[name] ?? null;
  }

  // --- Changes of the form -------------------------------------------------------------------------------------------

  protected onClass(value: string): void {
    this.state.cls = value;
    this.changed();
    void this.dropWhatNoLongerApplies(value);
  }

  /**
   * After a change of the class: the conditions on a field or a link the class does not have start again, and the
   * columns and sort keys it does not have go. The conditions on linked items keep their own fields.
   */
  private async dropWhatNoLongerApplies(cls: string): Promise<void> {
    const code = cls || this.rootClass();
    let list: FilterField[];
    try {
      list = await this.data.fieldsNow(code);
    } catch {
      return;
    }
    if (this.state.cls !== cls) {
      return; // the class changed again meanwhile
    }
    const mm = this.data.metamodel();
    clearUnknown(this.state.root, list, mm ? linkOptions(mm, [code]) : null);
    const known = new Set(list.map((f) => f.field));
    const columns = this.state.columns?.filter((c) => known.has(c)) ?? null;
    this.state.columns = columns && columns.length > 0 ? columns : null;
    const sort = this.state.sort?.filter((s) => known.has(s.field)) ?? null;
    this.state.sort = sort && sort.length > 0 ? sort : null;
    this.changed();
  }

  protected onText(value: string): void {
    this.state.text = value;
    this.changed();
  }

  /** The value of the field "As of": the `at` of the form in local time. */
  protected atInput(): string {
    const at = this.form().at;
    return at ? localInput(at) : '';
  }

  protected onAt(value: string): void {
    this.state.at = atOfInput(value) ?? '';
    this.changed();
  }

  protected asOf(at: string): Date | null {
    return atDate(at);
  }

  /** The same search, now. */
  protected backToToday(): void {
    this.state.at = '';
    this.changed();
    const query: SearchQuery = { ...this.applied() };
    delete query.at;
    void this.go(query);
  }

  protected onObsolete(checked: boolean): void {
    this.state.includeObsolete = checked;
    this.changed();
  }

  /** Focus a control once the page shows the change (the change detection runs first: it was scheduled before). */
  private focus(id: string): void {
    clearTimeout(this.focusTimer);
    this.focusTimer = setTimeout(() => document.getElementById(id)?.focus());
  }

  // --- Columns and sort: they change the search at once ------------------------------------------------------------

  protected columnLabel(code: string): string {
    const known = this.fields(this.state.cls || this.rootClass()).find((f) => f.field === code);
    if (known) {
      return known.label;
    }
    const [head, rest] = code.split(':');
    return words(rest ?? head);
  }

  protected sortable(code: string): boolean {
    return this.fields(this.state.cls || this.rootClass()).find((f) => f.field === code)?.sortable ?? false;
  }

  protected ariaSort(code: string): SortDirection | null {
    const first = (this.applied().sort ?? DEFAULT_SORT)[0];
    if (first?.field !== code) {
      return null;
    }
    return (first.dir ?? 'asc') === 'asc' ? 'ascending' : 'descending';
  }

  protected sortIcon(code: string): IconNode {
    const sorted = this.ariaSort(code);
    return sorted === 'ascending' ? arrowUp : sorted === 'descending' ? arrowDown : arrowUpDown;
  }

  protected sortBy(code: string): void {
    this.state.sort = nextSort(this.applied().sort ?? null, code);
    this.applyView();
  }

  protected moveColumn(i: number, by: number): void {
    const list = [...this.shownColumns()];
    const [c] = list.splice(i, 1);
    list.splice(i + by, 0, c);
    this.state.columns = list;
    this.applyView();
  }

  protected removeColumn(i: number): void {
    const list = [...this.shownColumns()];
    list.splice(i, 1);
    this.state.columns = list;
    this.applyView();
  }

  protected addColumn(code: string): void {
    if (code) {
      this.state.columns = [...this.shownColumns(), code];
      this.applyView();
    }
  }

  /** The search as it was last run, with the columns and the sort of the form. */
  private applyView(): void {
    this.changed();
    const view = toQuery({ ...emptyState(), columns: this.state.columns, sort: this.state.sort });
    const query: SearchQuery = { ...this.applied() };
    delete query.columns;
    delete query.sort;
    if (view.columns) {
      query.columns = view.columns;
    }
    if (view.sort) {
      query.sort = view.sort;
    }
    void this.go(query);
  }

  // --- Export -----------------------------------------------------------------------------------------------------

  /** Download the search that was run (the query of the address), with the options of the panel. */
  protected async download(): Promise<void> {
    if (this.exporting()) {
      return;
    }
    this.exporting.set(true);
    this.exportError.set(null);
    this.exported.set(null);
    const format = this.exportFormat();
    try {
      const file = await this.searchApi.exportFile(this.applied(), {
        format,
        headers: this.exportHeaders(),
        ...(format === 'csv' ? { separator: this.exportSeparator() } : {}),
      });
      saveFile(file.blob, file.name);
      this.exported.set(file.name);
    } catch (e) {
      this.exportError.set(
        e instanceof ApiError && e.status === 429 ? 'Other exports are running. Try again in a moment.' : refusal(e, 'The file'),
      );
    } finally {
      this.exporting.set(false);
    }
  }

  // --- Search -----------------------------------------------------------------------------------------------------

  protected async submit(): Promise<void> {
    const ticket = ++this.submitted;
    const places: Places = new Map();
    const query = toQuery(this.state, places);
    this.formError.set(null);
    this.topErrors.set({});
    const gaps = missing(this.state);
    this.nodeErrors.set(gaps);
    if (gaps.size > 0) {
      this.formError.set('Some conditions are not complete. See the messages under them.');
      this.focusError(gaps.keys().next().value);
      return;
    }
    try {
      const check = await this.searchApi.check(query);
      if (ticket !== this.submitted) {
        return; // a newer search was asked, or the address changed
      }
      if (!check.valid) {
        const nodes = new Map<number, string>();
        const top: Record<string, string> = {};
        const groups = groupKeys(this.state.root);
        for (const e of check.errors) {
          const placed = placeError(e, places);
          if (placed.key !== null && !groups.has(placed.key)) {
            nodes.set(placed.key, placed.message);
          } else if (placed.top) {
            top[placed.top] = placed.message;
          } else {
            this.formError.set(placed.message);
          }
        }
        this.nodeErrors.set(nodes);
        this.topErrors.set(top);
        if (!this.formError()) {
          this.formError.set('The search cannot run. See the messages on the form.');
        }
        const first = nodes.keys().next().value;
        if (first !== undefined) {
          this.focusError(first);
        } else if (top['class'] || top['text'] || top['at']) {
          this.focus(top['class'] ? 's-class' : top['text'] ? 's-text' : 's-at');
        }
        return;
      }
    } catch (e) {
      if (ticket === this.submitted) {
        this.formError.set(refusal(e, 'The search could not be checked'));
      }
      return;
    }
    await this.go(query);
  }

  private focusError(key: number | undefined): void {
    if (key !== undefined) {
      this.focus(`s-${key}-first`);
    }
  }

  protected startAgain(): void {
    this.submitted++;
    this.state = emptyState();
    this.nodeErrors.set(new Map());
    this.topErrors.set({});
    this.formError.set(null);
    this.changed();
    void this.go({ v: 1 });
  }

  /** Keep the query in the address and search; a query too long for an address is searched without it. */
  private async go(query: SearchQuery): Promise<void> {
    const text = toAddress(query);
    const empty = text === toAddress({ v: 1 });
    if (text.length > MAX_ADDRESS_LENGTH) {
      this.tooLong.set(true);
      this.applied.set(query);
      // `merge` keeps the other parameters of the address, such as `saved` (the saved search whose filter is edited).
      await this.router.navigate([], { relativeTo: this.route, queryParams: { [QUERY_PARAM]: null, offset: null }, queryParamsHandling: 'merge' });
      void this.run(query, 0);
      return;
    }
    this.tooLong.set(false);
    const current = this.route.snapshot.queryParamMap;
    if ((current.get(QUERY_PARAM) || toAddress({ v: 1 })) === text && !current.get('offset')) {
      this.applied.set(query);
      void this.run(query, 0); // the same address: the router does not navigate, so search again here
      return;
    }
    this.own = text;
    await this.router.navigate([], { relativeTo: this.route, queryParams: { [QUERY_PARAM]: empty ? null : text, offset: null }, queryParamsHandling: 'merge' });
  }

  /** A new address: read its query into the form when it differs, and search. */
  private fromAddress(param: string | null, offset: number): void {
    const own = this.own;
    this.own = null;
    let query: SearchQuery;
    try {
      query = fromAddress(param) ?? (this.tooLong() ? this.applied() : { v: 1 });
    } catch (e) {
      this.latest++; // an answer still on its way must not replace this message
      this.submitted++;
      this.tooLong.set(false);
      this.page.set(null);
      this.error.set(e instanceof Error ? e.message : 'The search in the address of the page is not valid.');
      return;
    }
    if (param) {
      this.tooLong.set(false);
    }
    // A query from outside (a reload, a link, the back and forward buttons) fills the form. The query this page put in
    // the address (after a search, or a change of the columns or the sort) and another page of the same search leave
    // the conditions being built as they are.
    const text = toAddress(query);
    if (text !== own && text !== toAddress(this.applied()) && text !== toAddress(toQuery(this.state))) {
      this.submitted++;
      this.state = fromQuery(query);
      this.nodeErrors.set(new Map());
      this.topErrors.set({});
      this.formError.set(null);
      this.changed();
    }
    if (text !== toAddress(this.applied())) {
      this.ticked.set(new Set());
    }
    this.applied.set(query);
    void this.run(query, offset);
  }

  private async run(query: SearchQuery, offset: number): Promise<void> {
    const ticket = ++this.latest;
    try {
      const page = await this.searchApi.search(query, PAGE_SIZE, offset);
      if (ticket === this.latest) {
        this.page.set(page);
        this.error.set(null);
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.page.set(null);
        this.error.set(refusal(e, 'The search'));
      }
    }
  }

  // --- Bulk delete (ADR 0060) -----------------------------------------------------------------------------------------

  protected tick(id: string, on: boolean): void {
    const next = new Set(this.ticked());
    if (on) {
      next.add(id);
    } else {
      next.delete(id);
    }
    this.ticked.set(next);
  }

  protected allTicked(p: SearchPage): boolean {
    const ticked = this.ticked();
    return p.items.length > 0 && p.items.every((i) => ticked.has(i.id));
  }

  protected tickPage(p: SearchPage, on: boolean): void {
    const next = new Set(this.ticked());
    for (const item of p.items) {
      if (on) {
        next.add(item.id);
      } else {
        next.delete(item.id);
      }
    }
    this.ticked.set(next);
  }

  /** The page "Delete items" with the ticked items. */
  protected deleteTicked(): void {
    this.bulkTicked('delete');
  }

  /** The page "Delete items" with every result of the search. */
  protected deleteAll(): void {
    this.bulkAll('delete');
  }

  /** The page "Delete items" or "Change items" with the ticked items. */
  protected bulkTicked(page: 'delete' | 'update'): void {
    void this.router.navigate([`/bulk/${page}`], { state: { [BULK_STATE]: { ids: [...this.ticked()] } } });
  }

  /** The page "Delete items" or "Change items" with every result of the search. */
  protected bulkAll(page: 'delete' | 'update'): void {
    void this.router.navigate([`/bulk/${page}`], { state: { [BULK_STATE]: { query: this.applied() } } });
  }

  /** The total the pages count with: the engine pages up to an offset of 10,000, so there is no Next past it. */
  protected pagedTotal(p: SearchPage): number {
    return Math.min(p.total, MAX_OFFSET + p.limit);
  }

  /** A cell as text: names for codes, the name of an organization or a model, lists joined. */
  protected cell(column: string, value: unknown): string {
    if (value === null || value === undefined) {
      return '';
    }
    if (column === 'class' && typeof value === 'string') {
      return this.classLabel(value);
    }
    if (column === 'eol_status' && typeof value === 'string') {
      return eolStatusText(value);
    }
    const choice = this.fields(this.state.cls || this.rootClass())
      .find((f) => f.field === column)
      ?.values?.find((v) => v.code === value);
    if (choice) {
      return choice.label;
    }
    if (Array.isArray(value)) {
      return value.map((v) => this.cell('', v)).join(', ');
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
}

/** The keys of the groups of a form, the conditions of linked items included: an error there is about the whole form. */
function groupKeys(group: GroupNode, out = new Set<number>()): Set<number> {
  out.add(group.key);
  for (const node of group.items) {
    if (node.kind === 'group') {
      groupKeys(node, out);
    } else if (node.kind === 'link') {
      groupKeys(node.inner, out);
    }
  }
  return out;
}

type ExportFormat = NonNullable<ExportOptions['format']>;
type ExportSeparator = NonNullable<ExportOptions['separator']>;
type ExportHeaders = NonNullable<ExportOptions['headers']>;

/** The words of a refused call: the message of the engine (a 422 or a 503 names what to change), or a plain error. */
function refusal(e: unknown, what: string): string {
  if (e instanceof ApiError && (e.status === 422 || e.status === 503)) {
    if (e.message) {
      return placeError(e.message, new Map()).message;
    }
    const body = e.body as { detail?: { msg?: string }[] } | null;
    const first = Array.isArray(body?.detail) ? body.detail[0]?.msg : undefined;
    return first ? `The search is not valid: ${first.replace(/^Value error, /, '')}.` : 'The search is not valid.';
  }
  return errorText(e instanceof ApiError ? e.status : null, what);
}
