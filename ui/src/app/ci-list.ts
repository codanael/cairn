import { DatePipe } from '@angular/common';
import { Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { CiClass, CiPage } from './api';
import { ApiError, ApiService } from './api.service';
import { Rights } from './rights';
import { CRITICALITIES, EOL_STATUSES, classOptions, criticalityOf, eolStatusOf, eolStatusText, errorText, modelText, words } from './format';
import { MyDashboards } from './my-dashboards';
import { MySearches } from './my-searches';
import { OrganizationChoice, organizationChoices } from './party';
import { Empty } from './ui/empty';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Pagination } from './ui/pagination';
import { Crit, Eos, OrgTag } from './ui/status';
import { Table, TableScroll } from './ui/table';
import { TableToolbar } from './ui/table-toolbar';

const PAGE_SIZE = 50;
/** The words of a search everywhere, at most (the API refuses more). */
const MAX_WORDS = 5;

/** The number of words of a search everywhere, split as the API splits them: at spaces, tabs and line breaks. */
function searchWords(text: string): number {
  return text.split(/[ \t\r\n]+/).filter((w) => w !== '').length;
}

@Component({
  selector: 'app-ci-list',
  imports: [Crit, DatePipe, Empty, Eos, Loading, Message, MyDashboards, MySearches, OrgTag, PageHeader, Pagination, RouterLink, Table, TableScroll, TableToolbar],
  host: { class: 'c-page--list' },
  template: `
    <header appPageHeader heading="Configuration items">
      <ng-container ngProjectAs="[pageActions]">
        <!-- "New configuration item" stays the first action: the keyboard reaches it first after the top bar. -->
        @if (rights.canWriteOrg() && rights.can('create')) {
          <a class="c-btn c-btn--primary" routerLink="/cis/new" [queryParams]="cls() ? { class: cls() } : {}">New configuration item</a>
        }
        @if (rights.canWriteOrg() && rights.can('import')) {
          <a routerLink="/import">Import from a CSV file</a>
          <a routerLink="/import/file">Import with a column mapping</a>
        }
        @if (rights.can('delete')) {
          <a routerLink="/deleted">Deleted items</a>
        }
      </ng-container>
    </header>
    <div class="filters" role="search">
      <label>
        {{ everywhere() ? 'Name, attributes or identifiers' : 'Name' }}
        <input
          type="search"
          #search
          [value]="q()"
          (input)="onSearch(search.value)"
          [placeholder]="everywhere() ? 'Parts of a name, an address, a serial number' : 'Part of a name'"
        />
      </label>
      <!-- Not a wrapping label: its name would include the option "Name". -->
      <div class="field">
        <label for="ci-list-in">Search in</label>
        <select id="ci-list-in" #where (change)="onWhere(where.value)">
          <option value="name" [selected]="!everywhere()">Name</option>
          <option value="everywhere" [selected]="everywhere()">Everywhere</option>
        </select>
      </div>
      <!-- Not a wrapping label: its name would include every class, so "Name" would match a class like "Namespace". -->
      <div class="field">
        <label for="ci-list-class">Class</label>
        <select id="ci-list-class" #choice (change)="onClass(choice.value)">
          <option value="" [selected]="!cls()">All classes</option>
          @for (c of options(); track c.code) {
            <option [value]="c.code" [selected]="c.code === cls()" [style.padding-left.em]="c.depth * 1.5">{{ c.label }}</option>
          }
        </select>
      </div>
      <label>
        Criticality
        <select #crit (change)="onCriticality(crit.value)">
          <option value="" [selected]="!criticality()">Any criticality</option>
          @for (c of criticalities; track c) {
            <option [value]="c" [selected]="c === criticality()">{{ words(c) }}</option>
          }
        </select>
      </label>
      <label>
        End of support
        <select #eol (change)="onEol(eol.value)">
          <option value="" [selected]="!eolStatus()">Any</option>
          @for (s of eolStatuses; track s) {
            <option [value]="s" [selected]="s === eolStatus()">{{ eolStatusText(s) }}</option>
          }
        </select>
      </label>
      @if (orgChoices().length > 1 || organization()) {
        <label>
          Organization
          <select #org (change)="onOrganization(org.value)">
            <option value="" [selected]="!organization()">All organizations</option>
            @for (o of filterChoices(); track o.id) {
              <option [value]="o.id" [selected]="o.id === organization()">{{ o.label }}</option>
            }
          </select>
        </label>
        @if (organization()) {
          <label class="check">
            <input type="checkbox" #sub [checked]="withSubs()" (change)="onSubs(sub.checked)" />
            Include sub-organizations
          </label>
        }
      }
      <label class="check">
        <input type="checkbox" #retired [checked]="showRetired()" (change)="onRetired(retired.checked)" />
        Show retired items
      </label>
    </div>
    <!-- Loaded after the list, in its own download (ADR 0023). -->
    @defer (on immediate) {
      <app-my-searches />
      <app-my-dashboards />
    }
    @if (productModel()) {
      <p class="actions" id="model-filter">
        <span>Only the items with the product model or operating system {{ modelLabel() }}.</span>
        <button type="button" class="link" (click)="onModel(null)">Show all items</button>
      </p>
    }

    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (page(); as p) {
      <div appTableToolbar [density]="p.items.length > 0">
        <p class="c-table-toolbar__count" aria-live="polite">
          @if (p.total === 0) {
            No configuration items match.
          } @else {
            Showing {{ p.offset + 1 }}–{{ p.offset + p.items.length }} of {{ p.total }}
          }
        </p>
      </div>
      @if (p.items.length > 0) {
        <div appTableScroll label="Configuration items" [top]="p.offset">
          <table appTable>
            <caption class="visually-hidden">
              Configuration items
            </caption>
            <thead>
              <tr>
                <th scope="col">Name</th>
                <th scope="col">Class</th>
                <th scope="col">Lifecycle</th>
                @if (showCriticality()) {
                  <th scope="col">Criticality</th>
                }
                @if (orgChoices().length > 1) {
                  <th scope="col">Organization</th>
                }
                @if (showEol()) {
                  <th scope="col">End of support</th>
                }
                <th scope="col">Last update</th>
              </tr>
            </thead>
            <tbody>
              @for (ci of p.items; track ci.id) {
                <tr>
                  <th scope="row">
                    <a class="c-truncate c-table__primary" [routerLink]="['/cis', ci.id]">{{ ci.name }}</a>
                  </th>
                  <td>{{ label(ci.class) }}</td>
                  <td>{{ words(ci.lifecycle) }}</td>
                  @if (showCriticality()) {
                    <td>
                      @if (ci.criticality) {
                        <span [appCrit]="ci.criticality"></span>
                      } @else {
                        —
                      }
                    </td>
                  }
                  @if (orgChoices().length > 1) {
                    <td>
                      @if (ci.organization_name; as org) {
                        <span [appOrg]="org"></span>
                      } @else {
                        —
                      }
                    </td>
                  }
                  @if (showEol()) {
                    <td [class.eol-ended]="ci.eol_status === 'ended'">
                      @if (ci.eol_status && ci.eol_status !== 'unknown') {
                        <span [appEos]="ci.eol_status" [date]="ci.end_of_support"></span>
                      } @else {
                        —
                      }
                    </td>
                  }
                  <td class="u-num">{{ ci.updated_at | date: 'yyyy-MM-dd HH:mm' }}</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      } @else if (filtered()) {
        <div appEmpty>
          <p class="c-empty__text">Change the words of the search, or the filters.</p>
          <a routerLink="/">Clear the search and the filters</a>
        </div>
      }
      @if (p.total > 0) {
        <nav appPagination class="paging" [offset]="p.offset" [limit]="p.limit" [shown]="p.items.length" [total]="p.total"></nav>
      }
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class CiList {
  protected readonly rights = inject(Rights);
  private readonly api = inject(ApiService);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);

  protected readonly q = signal('');
  /** `?in=everywhere`: the words of the search are found in the name, the attribute values and the identifiers. */
  protected readonly everywhere = signal(false);
  protected readonly cls = signal('');
  protected readonly organization = signal('');
  protected readonly withSubs = signal(true);
  /** `?retired=show`: also the retired and disposed items, left out by default (ADR 0027). */
  protected readonly showRetired = signal(false);
  protected readonly criticality = signal<string>('');
  protected readonly criticalities = CRITICALITIES;
  protected readonly eolStatus = signal<string>('');
  protected readonly eolStatuses = EOL_STATUSES;
  protected readonly eolStatusText = eolStatusText;
  /** `?product_model=`: only the items with this model (a link of the product models page or of an item). */
  protected readonly productModel = signal('');
  /** The name of that model, once known; until then (or when it is not known) a plain phrase. */
  protected readonly modelLabel = signal('');
  /** The end-of-support column, when it says something: a filter on it, or an item of the page with a known status. */
  protected readonly showEol = computed(
    () => !!this.eolStatus() || !!this.productModel() || (this.page()?.items ?? []).some((i) => i.eol_status && i.eol_status !== 'unknown'),
  );
  /** The criticality column, when it says something: a filter on it, or an item of the page with one. */
  protected readonly showCriticality = computed(() => !!this.criticality() || (this.page()?.items ?? []).some((i) => i.criticality));
  /** The active organizations. With one or none, the column and the filter say nothing: hidden (unless a filter is set). */
  protected readonly orgChoices = signal<OrganizationChoice[]>([]);
  /**
   * The choices of the organization filter. A filter in the URL is always shown, even with one organization, and
   * even when it names an organization that is not in the list (inactive or unknown): a filter is never invisible.
   */
  protected readonly filterChoices = computed<OrganizationChoice[]>(() => {
    const choices = this.orgChoices();
    const current = this.organization();
    if (!current || choices.some((c) => c.id === current)) {
      return choices;
    }
    return [...choices, { id: current, label: 'Another organization (inactive or unknown)' }];
  });
  /** A search or a filter narrows the list: when nothing matches, the page offers to clear them. */
  protected readonly filtered = computed(
    () =>
      !!this.q() ||
      !!this.cls() ||
      !!this.organization() ||
      !!this.criticality() ||
      !!this.eolStatus() ||
      !!this.productModel() ||
      this.showRetired(),
  );
  protected readonly page = signal<CiPage | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly options = signal<{ code: string; label: string; depth: number }[]>([]);
  private labels = new Map<string, string>();
  private latest = 0;
  private timer: ReturnType<typeof setTimeout> | undefined;
  protected readonly words = words;

  constructor() {
    inject(DestroyRef).onDestroy(() => clearTimeout(this.timer));
    // The class list only feeds the filter and the class labels: a failure here must not hide the table.
    this.api.classes().then(
      (classes: CiClass[]) => {
        this.labels = new Map(classes.map((c) => [c.code, c.label]));
        this.options.set(classOptions(classes));
      },
      () => undefined,
    );
    void organizationChoices(this.api).then((choices) => this.orgChoices.set(choices));
    this.route.queryParamMap.pipe(takeUntilDestroyed()).subscribe((params) => {
      this.q.set(params.get('q') ?? '');
      this.everywhere.set(params.get('in') === 'everywhere');
      this.cls.set(params.get('class') ?? '');
      this.organization.set(params.get('organization') ?? '');
      this.criticality.set(criticalityOf(params.get('criticality')) ?? '');
      this.withSubs.set(params.get('sub') !== 'no');
      this.showRetired.set(params.get('retired') === 'show');
      this.eolStatus.set(eolStatusOf(params.get('eol_status')) ?? '');
      this.setModel(params.get('product_model') ?? '');
      const offset = Number(params.get('offset') ?? 0);
      void this.load(Number.isInteger(offset) && offset > 0 ? offset : 0);
    });
  }

  protected label(code: string): string {
    return this.labels.get(code) ?? words(code);
  }

  protected onSearch(value: string): void {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => void this.go({ q: value.trim() || null, offset: null }), 250);
  }

  protected onWhere(value: string): void {
    void this.go({ in: value === 'everywhere' ? 'everywhere' : null, offset: null });
  }

  protected onClass(value: string): void {
    void this.go({ class: value || null, offset: null });
  }

  protected onOrganization(value: string): void {
    void this.go({ organization: value || null, sub: null, offset: null });
  }

  protected onCriticality(value: string): void {
    void this.go({ criticality: value || null, offset: null });
  }

  protected onEol(value: string): void {
    void this.go({ eol_status: value || null, offset: null });
  }

  protected onModel(value: string | null): void {
    void this.go({ product_model: value, offset: null });
  }

  /** Remember the model filter and look up its name (only to show it). */
  private setModel(id: string): void {
    if (id === this.productModel()) {
      return;
    }
    this.productModel.set(id);
    this.modelLabel.set('you chose');
    if (id) {
      this.api.productModels({ id: [id] }).then(
        (models) => this.productModel() === id && models[0] && this.modelLabel.set(modelText(models[0])),
        () => undefined,
      );
    }
  }

  protected onRetired(checked: boolean): void {
    void this.go({ retired: checked ? 'show' : null, offset: null });
  }

  protected onSubs(checked: boolean): void {
    void this.go({ sub: checked ? null : 'no', offset: null });
  }

  private go(params: Record<string, string | null>): Promise<boolean> {
    return this.router.navigate([], { relativeTo: this.route, queryParams: params, queryParamsHandling: 'merge' });
  }

  private async load(offset: number): Promise<void> {
    const ticket = ++this.latest;
    const level = criticalityOf(this.criticality());
    const eol = eolStatusOf(this.eolStatus());
    const everywhere = this.everywhere() && !!this.q();
    if (everywhere && searchWords(this.q()) > MAX_WORDS) {
      this.page.set(null);
      this.error.set(`Search with ${MAX_WORDS} words at most.`);
      return;
    }
    try {
      const page = await this.api.listCis({
        q: this.q() || undefined,
        everywhere: everywhere || undefined,
        class: this.cls() || undefined,
        organization: this.organization() || undefined,
        include_sub_organizations: this.organization() ? this.withSubs() : undefined,
        criticality: level ? [level] : undefined,
        product_model: this.productModel() || undefined,
        eol_status: eol ? [eol] : undefined,
        include_obsolete: this.showRetired() || undefined,
        limit: PAGE_SIZE,
        offset,
      });
      if (ticket === this.latest) {
        this.page.set(page);
        this.error.set(null);
      }
    } catch (e) {
      if (ticket === this.latest) {
        const status = e instanceof ApiError ? e.status : null;
        this.page.set(null);
        this.error.set(
          status === 422 ? 'This class, organization or product model is not known. Choose another one.' : errorText(status, 'The list of configuration items'),
        );
      }
    }
  }
}
