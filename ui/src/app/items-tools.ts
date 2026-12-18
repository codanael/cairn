import { Component, Injector, computed, effect, inject, input, model, signal } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router } from '@angular/router';
import { map } from 'rxjs';
import { Condition, FilterField, SearchQuery } from './api';
import { AsOfBanner } from './as-of-banner';
import { atOfInput, localInput } from './at-time';
import { ItemsBulk } from './items-bulk';
import { ItemsFilters } from './items-filters';
import { ItemsPeek } from './items-peek';
import { ListRow, MORE_PARAM } from './items-view';
import { LIST_COLUMNS, MoreQuery, baseOf, listOf, listQuery, moreOf } from './items-view-run';
import { MyDashboards } from './my-dashboards';
import { MySearches } from './my-searches';
import { OrgScope } from './org-scope';
import { ApiService } from './api.service';
import { modelText } from './format';
import { SearchApi } from './search-api';
import { SearchColumns } from './search-columns';
import { SearchExport } from './search-export';
import { toAddress } from './search-query';

/**
 * The parts of the item list loaded after it: "My searches", "My dashboards", the line of the product model filter,
 * and the folded tools (UX plan idea 4, step U10): "More filters" (the condition builder of the search
 * page), "Columns", "As of a date" and "Export", the same parts as on the search page. Each puts its choice in the
 * address (`?query=`, a query of the engine with the conditions, the columns and the date); the list then runs on
 * the filter engine. It also holds the bulk bar of the ticked items (`ticked`) and the Drawer of "Peek" (`peek`). The
 * item list loads this part after itself (`@defer`).
 */
@Component({
  selector: 'app-items-tools',
  imports: [AsOfBanner, ItemsBulk, ItemsFilters, ItemsPeek, MyDashboards, MySearches, SearchColumns, SearchExport],
  styles: `
    .tools { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2) var(--space-3); margin: var(--space-2) 0; }
    .as-of { display: inline-flex; align-items: center; gap: var(--space-2); font-size: 13px; font-weight: 600; color: var(--text-muted); }
    .as-of input { font-weight: 400; }
  `,
  template: `
    <app-my-searches />
    <app-my-dashboards />
    @if (filters().productModel) {
      <p class="actions" id="model-filter">
        <span>Only the items with the product model or operating system {{ modelLabel() }}.</span>
        <button type="button" class="link" (click)="showAllModels()">Show all items</button>
      </p>
    }
    @if (at(); as at) {
      <app-as-of-banner bannerId="l-as-of" [at]="at" (today)="setAt(null)" />
    }
    <div class="tools">
      <button type="button" (click)="showFilters.set(!showFilters())" [attr.aria-expanded]="showFilters()" aria-controls="l-filters">More filters{{ conditions() ? ' (' + conditions() + ')' : '' }}</button>
      <app-search-columns prefix="l" label="Columns" [columns]="columns()" [fields]="fields()" (opened)="loadFields()" (changed)="setColumns($event)" />
      <label class="as-of">
        As of
        <input type="datetime-local" step="1" [value]="atInput()" (change)="setAt(atOfInput($any($event.target).value))" />
      </label>
      @if (exportQuery(); as q) {
        <app-search-export prefix="l" [query]="q" what="this list" />
      }
    </div>
    @if (showFilters() || conditions()) {
      <app-items-filters [where]="more()?.where ?? null" [cls]="cls()" [open]="showFilters()" (applied)="setWhere($event)" />
    }
    @if (ticked().size > 0) {
      <app-items-bulk [ids]="ticked()" [query]="exportQuery()" (cleared)="ticked.set(none)" />
    }
    @if (peek(); as one) {
      <app-items-peek [id]="one.id" [classLabel]="classLabel()" (closed)="peek.set(null)" />
    }
  `,
})
export class ItemsTools {
  /** The ticked items of the list; the bulk bar shows while one is. "Clear the ticks" empties it. */
  readonly ticked = model.required<ReadonlySet<string>>();
  /** The item of "Peek", or null; closing the Drawer sets it to null. */
  readonly peek = model<ListRow | null>(null);
  /** The label of the class of that item. */
  readonly classLabel = input('');

  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);
  private readonly injector = inject(Injector);
  private readonly api = inject(SearchApi);
  private readonly items = inject(ApiService);
  /** The list of the address: its view, its filters and `?query=`; another page of it is the same list. */
  private readonly address = toSignal(this.route.queryParamMap.pipe(map(listOf)), { requireSync: true });
  private readonly list = computed(() => this.address(), { equal: (a, b) => JSON.stringify(a) === JSON.stringify(b) });
  private readonly orgScope = inject(OrgScope);
  /** The filters of the list, with the organization scope of the top bar (UX plan step U18). */
  protected readonly filters = computed(() => ({ ...this.list().filters, scope: this.orgScope.ids(), shared: this.orgScope.sharedIds() }));
  private readonly view = computed(() => this.list().view);
  private readonly productModel = computed(() => this.filters().productModel);
  /** The query of the view (null while it loads, or when it cannot): a saved search can name a class and a date. */
  private readonly base = signal<SearchQuery | null>(null);
  /** The ticket of the last read of the view: an older answer that comes later is dropped. */
  private latest = 0;
  /** The ticked items belong to one list: the address without its page and without its columns. */
  private tickedFor = '';

  protected readonly atOfInput = atOfInput;
  protected readonly none: ReadonlySet<string> = new Set();
  /** The name of the model of the filter, once known; until then (or when it is not known) a plain phrase. */
  protected readonly modelLabel = signal('you chose');
  protected readonly showFilters = signal(false);
  protected readonly fields = signal<FilterField[]>([]);
  private fieldsOf = '';
  /** The parts of `?query=`; null when there are none, or when the value is not a query (the list says so). */
  protected readonly more = computed<MoreQuery | null>(() => {
    try {
      return moreOf(this.list().more);
    } catch {
      return null;
    }
  });
  /** The number of conditions of "More filters". */
  protected readonly conditions = computed(() => {
    const where = this.more()?.where;
    return !where ? 0 : 'and' in where ? where.and.length : 1;
  });
  /** The columns of the table: the chosen ones, or those of the list. */
  protected readonly columns = computed(() => this.more()?.columns ?? LIST_COLUMNS);
  /** The class of the list: that of the view (a saved search), else that of the filter; its fields are those shown. */
  protected readonly cls = computed(() => this.base()?.class || this.filters().cls);
  /** The date of the list: that of `?query=` (null: today), else that of the view; null for today. */
  protected readonly at = computed(() => {
    const at = this.more()?.at;
    return at !== undefined ? at : (this.base()?.at ?? null);
  });
  protected readonly atInput = computed(() => {
    const at = this.at();
    return at ? localInput(at) : '';
  });
  /** The query of the list as the table shows it: the file of "Export" holds these items and columns. */
  protected readonly exportQuery = computed<SearchQuery | null>(() => {
    const base = this.base();
    return base ? { ...listQuery(base, this.filters(), this.more()), columns: [...this.columns()] } : null;
  });

  constructor() {
    // A new list (other filters, another view): the ticks go. Another page, or other columns, keep them.
    effect(() => {
      const { view, filters, more } = this.list();
      let where: unknown = more;
      try {
        const parts = moreOf(more);
        where = [parts?.where ?? null, parts?.at === undefined ? 'no date' : parts.at];
      } catch {
        // Not a query: the text itself.
      }
      const list = JSON.stringify({ view, filters, where, scope: this.orgScope.ids() });
      if (list !== this.tickedFor) {
        if (this.tickedFor) {
          this.ticked.set(this.none);
        }
        this.tickedFor = list;
      }
    });
    // The query of the view, read again only when the view changes.
    effect(() => {
      const view = this.view();
      const ticket = ++this.latest;
      this.base.set(null);
      void baseOf(view, this.injector).then(
        ({ query }) => ticket === this.latest && this.base.set(query),
        () => ticket === this.latest && this.base.set(null),
      );
    });
    // The name of the model of the filter (only to show it).
    effect(() => {
      const id = this.productModel();
      this.modelLabel.set('you chose');
      if (id) {
        this.items.productModels({ id: [id] }).then(
          (models) => this.productModel() === id && models[0] && this.modelLabel.set(modelText(models[0])),
          () => undefined,
        );
      }
    });
    effect(() => {
      // The labels of chosen columns, before the panel opens.
      if (this.more()?.columns) {
        this.loadFields();
      }
    });
  }

  /** The fields of the class of the list: the labels and the choices of "Columns". */
  protected loadFields(): void {
    const cls = this.cls() || 'ci';
    if (cls === this.fieldsOf) {
      return;
    }
    this.fieldsOf = cls;
    this.api.fields(cls).then(
      (list) => this.fields.set(list),
      () => (this.fieldsOf = ''),
    );
  }

  protected showAllModels(): void {
    void this.router.navigate([], { relativeTo: this.route, queryParams: { product_model: null, offset: null }, queryParamsHandling: 'merge' });
  }

  protected setColumns(columns: string[]): void {
    this.go({ ...this.more(), columns });
  }

  /** Show the list as of this date; null for today (also when the view is a saved search with a date). */
  protected setAt(at: string | null): void {
    const next: MoreQuery = { ...this.more() };
    delete next.at;
    this.go(at ? { ...next, at } : this.base()?.at ? { ...next, at: null } : next);
  }

  protected setWhere(where: Condition | null): void {
    const next: MoreQuery = { ...this.more() };
    delete next.where;
    this.go(where ? { ...next, where } : next);
  }

  /** Put the parts in the address (none: no `?query=`), back to the first page. */
  private go(more: MoreQuery): void {
    const empty = !more.where && !more.columns?.length && more.at === undefined;
    const text = empty ? null : toAddress({ v: 1, ...more });
    void this.router.navigate([], { relativeTo: this.route, queryParams: { [MORE_PARAM]: text, offset: null }, queryParamsHandling: 'merge' });
  }
}
